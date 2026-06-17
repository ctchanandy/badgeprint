# Badgeprint Setup Guide (Ubuntu) - Local Development and Production

This guide is written for a brand-new Ubuntu machine and a first-time user of this project.

It covers:

1. System dependencies you must install first
2. Local development setup
3. First data bootstrap (so the app is actually usable)
4. Brother label printer readiness (USB and network)
5. Production deployment with Gunicorn + Nginx + systemd
6. Operational and security checklist

Repository root files referenced:

- `manage.py`
- `requirements.txt`
- `config/settings.py`
- `scripts/import_participants_csv.py`
- `scripts/eventbrite-import.py`
- `scripts/sample_participants.csv`
- `db.sqlite3` (default local DB)

---

## 1) Ubuntu Prerequisites (Install First)

Run on Ubuntu 22.04/24.04:

```bash
sudo apt update
sudo apt install -y \
  python3 python3-venv python3-dev python3-pip \
  build-essential pkg-config \
  libjpeg-dev zlib1g-dev libfreetype6-dev liblcms2-dev libwebp-dev libtiff-dev \
  libusb-1.0-0 libusb-1.0-0-dev \
  sqlite3 nginx curl git
```

Why these matter:

- Build tools + `python3-dev`: needed by some Python packages with native extensions.
- Image libs: required by `pillow`.
- USB libs: required when using Brother printer over USB.
- `nginx`: needed for the production setup in this guide.

---

## 2) Get the Code

```bash
git clone <your-repository-url> badgeprint
cd badgeprint
```

---

## 3) Create Python Environment and Install App Dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

Optional but recommended when using USB printing:

```bash
pip install pyusb
```

Installed from `requirements.txt`:

- Django 5.2.8
- djangorestframework 3.16.1
- pillow 11.3.0
- qrcode 8.2
- brother-ql 0.9.4
- requests 2.32.5
- netifaces 0.11.0

---

## 4) Configure Environment Variables

You can use either shell exports or a `.env` file. For new users, `.env` is easier.

### 4.1 Local development with `.env` (recommended)

Create `.env` in project root:

```bash
cat > .env <<'EOF'
DJANGO_SETTINGS_MODULE=config.settings
DEBUG=True
SECRET_KEY=dev-only-key-change-me
EOF
```

Load it for the current shell session:

```bash
set -a
source .env
set +a
```

Notes:

- In local development, any non-empty `SECRET_KEY` is acceptable.
- Do not reuse your dev key in production.

### 4.2 Production key requirements

For production:

- `DEBUG` must be `False`.
- `SECRET_KEY` must be strong and random.
- Confirm additional required variables in `config/settings.py`.

Generate a secure Django key:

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

### Option A: Create event + participants manually in Django admin

1. Open admin.
2. Create at least one Event.
3. Add participants under that Event.

### Option B: Import participants from CSV

Use the provided script:

```bash
python scripts/import_participants_csv.py \
  --settings config.settings \
  --event-id <event-uuid> \
  --csv scripts/sample_participants.csv
```

Dry-run first (recommended):

```bash
python scripts/import_participants_csv.py \
  --settings config.settings \
  --event-id <event-uuid> \
  --csv scripts/sample_participants.csv \
  --dry-run
```

### Option C: Eventbrite import path

If using Eventbrite exports, check:

- eventbrite-import.py
- eventbrite-import.py (repo root variant)

---

## 8) Brother Label Printer Readiness (Ubuntu)

The app can work with Brother label printers through either:

1. USB connection
2. Network connection (printer IP)

Choose the mode matching your setup.

## 8.1 If using USB-connected printer

### A) Install USB-related dependencies

You already installed `libusb` packages in Section 1.
Optionally install Python USB helper:

```bash
pip install pyusb
```

### B) Set user permissions

```bash
sudo usermod -aG lp,plugdev $USER
```

Log out and log back in, then verify:

```bash
groups
```

### C) Check USB detection

```bash
lsusb
```

Confirm your Brother device appears.

### D) Optional udev rule (if access issues persist)

Create rule file:

```bash
sudo nano /etc/udev/rules.d/99-brother-label-printer.rules
```

Example content (replace IDs with your printer values from `lsusb`):

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="04f9", ATTR{idProduct}=="xxxx", MODE="0666", GROUP="plugdev"
```

Reload rules:

```bash
sudo udevadm control --reload-rules
sudo udevadm trigger
```

## 8.2 If using network-connected printer (IP)

- Ensure printer and server are on reachable networks.
- Assign a stable IP to the printer (DHCP reservation or static IP).
- Configure the app’s printer target to that IP/connection setting used by your deployment.
- USB group permissions/udev rules are not required for network mode.

## 8.3 Quick package check

```bash
python -c "import brother_ql; print('brother_ql OK')"
```

---

## 9) Production Deployment (Single Ubuntu Server)

This section uses:

- Gunicorn as WSGI app server
- systemd for process supervision
- Nginx as reverse proxy/static server

Assumptions:

- App path: `/opt/badgeprint`
- Service user: `www-data`
- Public domain: `badgeprint.example.com`

Adjust as needed.

## 9.1 Prepare app directory

```bash
sudo mkdir -p /opt/badgeprint
sudo chown -R $USER:$USER /opt/badgeprint
cd /opt/badgeprint
git clone <your-repository-url> .
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
pip install gunicorn
```

## 9.2 Production environment variables

Create env file:

```bash
sudo nano /etc/badgeprint.env
```

Example:

```bash
DJANGO_SETTINGS_MODULE=config.settings
DEBUG=False
SECRET_KEY=<generated-strong-random-secret>
ALLOWED_HOSTS=badgeprint.example.com,www.badgeprint.example.com
CSRF_TRUSTED_ORIGINS=https://badgeprint.example.com,https://www.badgeprint.example.com
```

Note:

- Add any additional variables required by settings.py.
- Keep this file readable only by root and service account if needed.

Set permissions:

```bash
sudo chmod 640 /etc/badgeprint.env
sudo chown root:www-data /etc/badgeprint.env
```

## 9.3 Database migrations and static collection

```bash
cd /opt/badgeprint
source .venv/bin/activate
set -a; source /etc/badgeprint.env; set +a
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py check --deploy
```

Fix any `check --deploy` warnings before launch.

## 9.4 Create systemd service for Gunicorn

```bash
sudo nano /etc/systemd/system/badgeprint.service
```

Use:

```ini
[Unit]
Description=Badgeprint Gunicorn Service
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=/opt/badgeprint
EnvironmentFile=/etc/badgeprint.env
ExecStart=/opt/badgeprint/.venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120
Restart=always
RestartSec=5
KillSignal=SIGQUIT
TimeoutStopSec=30
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

Enable and start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable badgeprint
sudo systemctl start badgeprint
sudo systemctl status badgeprint
```

## 9.5 Nginx site config

```bash
sudo nano /etc/nginx/sites-available/badgeprint
```

Example config:

```nginx
server {
    listen 80;
    server_name badgeprint.example.com www.badgeprint.example.com;

    client_max_body_size 20m;

    location /static/ {
        alias /opt/badgeprint/staticfiles/;
        access_log off;
        expires 7d;
    }

    location /media/ {
        alias /opt/badgeprint/media/;
        access_log off;
        expires 1d;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120;
    }
}
```

Enable and reload:

```bash
sudo ln -s /etc/nginx/sites-available/badgeprint /etc/nginx/sites-enabled/badgeprint
sudo nginx -t
sudo systemctl reload nginx
```

## 9.6 HTTPS (recommended)

Use Let’s Encrypt:

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d badgeprint.example.com -d www.badgeprint.example.com
```

---

## 10) Logs and Troubleshooting

Gunicorn/systemd logs:

```bash
sudo journalctl -u badgeprint -f
```

Nginx logs:

```bash
sudo tail -f /var/log/nginx/error.log
sudo tail -f /var/log/nginx/access.log
```

Common issues:

- `DisallowedHost`: fix `ALLOWED_HOSTS`.
- Missing static assets: rerun `collectstatic`, verify Nginx `alias` paths.
- 502 from Nginx: Gunicorn service not running or wrong bind/port.
- Printer issues:
  - USB mode: check `lsusb`, group membership, udev rules, `pyusb`.
  - network mode: check printer IP reachability and app printer target config.

---

## 11) Production Hardening Checklist

- `DEBUG=False`
- Strong random `SECRET_KEY`
- Strict `ALLOWED_HOSTS`
- HTTPS enabled with valid certificates
- `CSRF_TRUSTED_ORIGINS` configured for HTTPS domains
- Run as non-root service user
- Regular OS and package updates
- Back up:
  - database (db.sqlite3 if using SQLite)
  - media directory (labels, generated assets)
- Monitor logs and set alerting

---

## 12) Database Choice Guidance

For quick starts and small deployments, SQLite (db.sqlite3) is acceptable.

For multi-user/production-grade reliability, prefer PostgreSQL:

- better concurrency
- better operational tooling
- safer scaling path

If you stay on SQLite in production, keep strict backup and maintenance discipline.

---

## 13) Daily Operations Quick Commands

```bash
# activate venv
source /opt/badgeprint/.venv/bin/activate

# apply schema changes
python manage.py migrate

# collect static assets
python manage.py collectstatic --noinput

# restart app service
sudo systemctl restart badgeprint

# service status
sudo systemctl status badgeprint
```
