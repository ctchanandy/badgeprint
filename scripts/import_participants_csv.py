#!/usr/bin/env python3
"""Import participants from a generic CSV file into badgeprint.

Expected CSV headers:
- first_name (required)
- last_name
- email
- phone
- company
- ticket_type
- code
- status
- other

Usage examples:
  python scripts/import_participants_csv.py \
    --settings config.settings \
    --event-id 11111111-2222-3333-4444-555555555555 \
    --csv participants.csv

  python scripts/import_participants_csv.py \
    --settings config.settings \
    --event-id 11111111-2222-3333-4444-555555555555 \
    --csv participants.csv \
    --dry-run
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path
from typing import Optional


CSV_FIELDS = [
    "first_name",
    "last_name",
    "email",
    "phone",
    "company",
    "ticket_type",
    "code",
    "status",
    "other",
]
VALID_STATUS = {"Attending", "Attended"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import Participant records from CSV into badgeprint."
    )
    parser.add_argument("--settings", required=True, help="Django settings module, e.g. config.settings")
    parser.add_argument("--event-id", required=True, help="Target event UUID")
    parser.add_argument("--csv", required=True, help="Path to CSV file")
    parser.add_argument("--encoding", default="utf-8", help="CSV encoding (default: utf-8)")
    parser.add_argument("--delimiter", default=",", help="CSV delimiter (default: ,)")
    parser.add_argument(
        "--dedupe-by",
        choices=["code", "email", "none"],
        default="code",
        help="How to detect duplicates inside the selected event (default: code)",
    )
    parser.add_argument(
        "--update-existing",
        action="store_true",
        help="Update existing participant records when dedupe key matches",
    )
    parser.add_argument(
        "--default-status",
        choices=sorted(VALID_STATUS),
        default="Attending",
        help="Status used when the CSV status cell is empty (default: Attending)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing to DB")
    return parser.parse_args()


def to_nullable(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def setup_django(settings_module: str) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    os.environ["DJANGO_SETTINGS_MODULE"] = settings_module

    import django  # pylint: disable=import-outside-toplevel

    django.setup()


def find_existing(event, participant_model, row_data: dict, dedupe_by: str):
    if dedupe_by == "none":
        return None

    if dedupe_by == "code":
        code = row_data.get("code")
        if not code:
            return None
        return participant_model.objects.filter(event=event, code=code).first()

    email = row_data.get("email")
    if not email:
        return None
    return participant_model.objects.filter(event=event, email=email).first()


def main() -> int:
    args = parse_args()
    setup_django(args.settings)

    from badgeprint.models import Event, Participant  # pylint: disable=import-outside-toplevel

    try:
        event = Event.objects.get(id=args.event_id)
    except Event.DoesNotExist:
        print(f"Error: Event not found: {args.event_id}")
        return 1

    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(f"Error: CSV file not found: {csv_path}")
        return 1

    created = 0
    updated = 0
    skipped = 0
    errors = 0

    with csv_path.open("r", newline="", encoding=args.encoding) as csvfile:
        reader = csv.DictReader(csvfile, delimiter=args.delimiter)
        if not reader.fieldnames:
            print("Error: CSV file has no header row")
            return 1

        fieldnames = {field.strip() for field in reader.fieldnames if field}
        if "first_name" not in fieldnames:
            print("Error: CSV must include header: first_name")
            return 1

        for line_number, row in enumerate(reader, start=2):
            row_data = {field: to_nullable(row.get(field)) for field in CSV_FIELDS}

            if not row_data["first_name"]:
                print(f"Line {line_number}: skipped, first_name is required")
                skipped += 1
                continue

            status = row_data["status"] or args.default_status
            if status not in VALID_STATUS:
                print(
                    f"Line {line_number}: invalid status '{status}'. "
                    f"Allowed: {', '.join(sorted(VALID_STATUS))}"
                )
                errors += 1
                continue
            row_data["status"] = status

            existing = find_existing(event, Participant, row_data, args.dedupe_by)
            if existing:
                if not args.update_existing:
                    skipped += 1
                    continue
                if not args.dry_run:
                    for field in CSV_FIELDS:
                        setattr(existing, field, row_data[field])
                    existing.save()
                updated += 1
                continue

            if not args.dry_run:
                Participant.objects.create(
                    event=event,
                    first_name=row_data["first_name"],
                    last_name=row_data["last_name"],
                    email=row_data["email"],
                    phone=row_data["phone"],
                    company=row_data["company"],
                    ticket_type=row_data["ticket_type"],
                    code=row_data["code"],
                    status=row_data["status"],
                    other=row_data["other"],
                    active=True,
                )
            created += 1

    action = "dry-run complete" if args.dry_run else "import complete"
    print(
        f"{action}: created={created}, updated={updated}, "
        f"skipped={skipped}, errors={errors}"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
