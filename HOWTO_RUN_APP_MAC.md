# Badgeprint Setup Guide (macOS) - Local Development and Production Notes

This guide is for a brand-new macOS machine and a first-time user of this project.

It covers:

1. System dependencies to install first
2. Local development setup
3. First data bootstrap (so the app is usable)
4. Brother label printer readiness (USB and network)
5. macOS production notes and Linux recommendation
6. Operational checks

Repository root files referenced:

- `manage.py`
- `requirements.txt`
- `config/settings.py`
- `scripts/import_participants_csv.py`
- `scripts/eventbrite-import.py`
- `scripts/sample_participants.csv`
- `db.sqlite3` (default local DB)

---

## 1) macOS Prerequisites (Install First)

## 1.1 Install Xcode Command Line Tools

```bash
xcode-select --install
```

## 1.2 Install Homebrew (if not already installed)

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

After install, follow Homebrew’s post-install message to add `brew` to your shell path.

## 1.3 Install required system packages

```bash
brew update
brew install \
  python@3.12 pkg-config \
  jpeg-turbo freetype lcms2 webp libtiff \
  libusb git curl sqlite
```

Why these matter:

- Build tools and Python headers are needed by some Python packages.
- Image libraries are required by `pillow`.
- `libusb` is needed if you use a Brother printer over USB.

---

## 2) Get the Code

```bash
git clone <your-repository-url> badgeprint
cd badgeprint
```

---

## 3) Create Python Environment and Install App Dependencies

Use Homebrew Python explicitly:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

Optional but recommended for USB printing:

```bash
pip install pyusb
```

Installed from requirements.txt:

- Django 5.2.8
- djangorestframework 3.16.1
- pillow 11.3.0
- qrcode 8.2
- brother-ql 0.9.4
- requests 2.32.5
- netifaces 0.11.0

---

## 4) Configure Environment Variables

For new users, a `.env` file is easiest.

## 4.1 Local development with `.env` (recommended)

Create `.env` in project root:

```bash
cat > .env <<'EOF'
DJANGO_SETTINGS_MODULE=config.settings
DEBUG=True
SECRET_KEY=dev-only-key-change-me
EOF
```

Load into current shell:

```bash
set -a
source .env
set +a
```

Notes:

- In local development, any non-empty `SECRET_KEY` is acceptable.
- Do not reuse dev keys in production.

## 4.2 Production key requirements

For production:

- `DEBUG` must be `False`.
- `SECRET_KEY` must be strong and random.
- Confirm additional required variables in settings.py.

Generate a secure key:

```bash
python - <<'PY'
from django.core.management.utils import get_random_secret_key
print(get_random_secret_key())
PY
```

---

## 5) Initialize Database and Admin User (Local)

```bash
python manage.py migrate
python manage.py createsuperuser
```

Optional sanity checks:

```bash
python manage.py check
python manage.py test
```

---

## 6) Run in Local Development Mode

```bash
python manage.py runserver 0.0.0.0:8000
```

Open:

- App: `http://127.0.0.1:8000/`
- Admin: `http://127.0.0.1:8000/admin/`

---

## 7) First-Run Data Bootstrap (Critical for New Users)

A fresh DB will have no events/participants. You must load data or create it in admin.

## Option A: Create event + participants manually in Django admin

1. Open admin.
2. Create at least one Event.
3. Add participants under that Event.

## Option B: Import participants from CSV

```bash
python import_participants_csv.py \
  --settings config.settings \
  --event-id <event-uuid> \
  --csv sample_participants.csv
```

Dry-run first:

```bash
python import_participants_csv.py \
  --settings config.settings \
  --event-id <event-uuid> \
  --csv sample_participants.csv \
  --dry-run
```

## Option C: Eventbrite import path

If using Eventbrite exports, check:

- eventbrite-import.py
- eventbrite-import.py (repo root variant)

---

## 8) Brother Label Printer Readiness (macOS)

The app can work with Brother printers in either mode:

1. USB connection
2. Network connection (printer IP)

Choose the mode matching your setup.

## 8.1 If using USB-connected printer

### A) Ensure USB libraries and optional helper are installed

```bash
brew install libusb
pip install pyusb
```

### B) Verify USB device is visible

On macOS, `lsusb` is usually unavailable by default. Use System Information:

```bash
system_profiler SPUSBDataType
```

Look for your Brother printer in the output.

### C) Quick Python package check

```bash
python -c "import brother_ql; print('brother_ql OK')"
```

Note:

- Linux `usermod` group commands and udev rules do not apply to macOS.

## 8.2 If using network-connected printer (IP)

- Ensure Mac and printer are on reachable networks.
- Assign a stable IP to the printer (DHCP reservation/static IP).
- Configure the app’s printer target to that IP/connection setting.
- USB-specific setup is not required for network mode.

---

## 9) Production Notes on macOS

For real production hosting, Linux is strongly recommended. Your Ubuntu guide is the primary production reference.

Why:

- Typical Django production stack relies on Linux tools (`systemd`, standard Nginx service layout).
- Operational tooling and automation are generally stronger on Linux servers.

If you still need to run long-lived services on macOS:

- Use `gunicorn` plus `launchd` (instead of `systemd`).
- You can install Nginx with Homebrew and run via `brew services`.
- Paths and service management will differ from Ubuntu instructions.

---

## 10) Optional macOS Service Examples (Lightweight)

These are convenience commands for local always-on testing, not a recommended internet-facing production setup.

## 10.1 Install runtime tools

```bash
brew install nginx
source .venv/bin/activate
pip install gunicorn
```

## 10.2 Run Gunicorn manually

```bash
set -a; source .env; set +a
python manage.py collectstatic --noinput
gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120
```

## 10.3 Run Nginx via Homebrew

```bash
brew services start nginx
```

Nginx config file location is typically:

- Apple Silicon: `/opt/homebrew/etc/nginx/nginx.conf`
- Intel Mac: `/usr/local/etc/nginx/nginx.conf`

---

## 11) Logs and Troubleshooting

Django/Gunicorn manual run logs:

- shown directly in terminal where command is running

Homebrew service list:

```bash
brew services list
```

Nginx config test (Homebrew install):

```bash
nginx -t
```

Common issues:

- `DisallowedHost`: fix `ALLOWED_HOSTS`.
- Static files missing: rerun `collectstatic`, verify Nginx paths.
- Printer issues:
  - USB mode: check `system_profiler SPUSBDataType`, `libusb`, `pyusb`.
  - network mode: verify printer IP reachability and app printer target config.

---

## 12) Security and Reliability Checklist

- `DEBUG=False` outside local dev
- Strong random `SECRET_KEY`
- Strict `ALLOWED_HOSTS`
- HTTPS for any external access
- Keep macOS, Homebrew packages, and Python dependencies updated
- Back up:
  - db.sqlite3 (if using SQLite)
  - media directory (labels, generated assets)
- For multi-user production, prefer PostgreSQL and Linux hosting

---

## 13) Daily Operations Quick Commands (macOS Local)

```bash
# from project root
source .venv/bin/activate
set -a; source .env; set +a

# apply schema changes
python manage.py migrate

# collect static assets
python manage.py collectstatic --noinput

# run local server
python manage.py runserver 0.0.0.0:8000
```
