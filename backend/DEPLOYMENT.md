# Deployment with Gunicorn

This project is configured to run with Gunicorn, a Python WSGI HTTP server for UNIX.

## Prerequisites

- Python 3.7+
- Virtual environment set up (`ven/` directory)
- All dependencies installed (see `requirements.txt`)

## Configuration

The Gunicorn configuration is in `gunicorn_config.py`:

- **Workers**: 6 workers (recommended for production)
- **Threads**: 2 threads per worker
- **Bind address**: `0.0.0.0:5000`
- **Timeout**: 120 seconds
- **Preload app**: Yes (loads the application before workers are forked)

## Running the Application

### Quick Start

Use the startup script:

```bash
./start_gunicorn.sh
```

### Manually

Activate the virtual environment and run Gunicorn:

```bash
source ven/bin/activate
gunicorn -c gunicorn_config.py app:app
```

### Custom Configuration

You can override the configuration via command line arguments:

```bash
# Use 5 workers instead of 6
gunicorn -w 5 -b 0.0.0.0:5000 app:app

# With the configuration file
gunicorn -c gunicorn_config.py --workers 5 app:app
```

## Production Deployment Recommendations

### 1. Use a Reverse Proxy (Nginx)

It's recommended to use Nginx as a reverse proxy in front of Gunicorn for better performance, static file serving, and SSL handling.

### 2. Process Management (systemd)

For production, set up a systemd service to manage the Gunicorn process:

Create `/etc/systemd/system/erp-shalon.service`:
```ini
[Unit]
Description=ERP Shalon Backend
After=network.target

[Service]
User=your-user
Group=www-data
WorkingDirectory=/home/ti-shalon/Documentos/ERP-Shalon-backend/backend
Environment="PATH=/home/ti-shalon/Documentos/ERP-Shalon-backend/backend/ven/bin"
ExecStart=/home/ti-shalon/Documentos/ERP-Shalon-backend/backend/ven/bin/gunicorn -c gunicorn_config.py app:app

[Install]
WantedBy=multi-user.target
```

Enable and start the service:
```bash
sudo systemctl enable erp-shalon
sudo systemctl start erp-shalon
```

### 3. Environment Variables

Make sure all required environment variables are properly set in the `.env` file or in your deployment environment.
