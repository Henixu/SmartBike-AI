# SmartBike AI: Backend (Django + PostgreSQL)

## Stack
Python 3.14 · Django 5.2 LTS · Django REST Framework · PostgreSQL 18 · Bootstrap 5 (Django templates)

## Layout
```
backend/
├── config/settings/{base,dev,prod}.py   # env-driven settings
├── apps/accounts/                       # custom User (roles CUSTOMER / ADMIN)
├── apps/core/                           # home page, /api/health/
├── templates/                           # base.html, navbar, footer
└── static/
```
`manage.py` uses `config.settings.dev`. WSGI/ASGI default to `config.settings.prod`.

## Setup (Windows, from the project root)
```powershell
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

1. Create the database (PostgreSQL 18 listens on port 5432):
   ```powershell
   & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -c "CREATE DATABASE smartbike;"
   ```
2. Fill `POSTGRES_PASSWORD` in `backend/.env` (template: `backend/.env.example`).
3. Migrate, create an administrator and run:
   ```powershell
   cd backend
   ..\.venv\Scripts\python manage.py migrate
   ..\.venv\Scripts\python manage.py createsuperuser
   ..\.venv\Scripts\python manage.py runserver
   ```
4. Open <http://127.0.0.1:8000/>, <http://127.0.0.1:8000/admin/> and <http://127.0.0.1:8000/api/health/>.
