"""Production entry point.
gunicorn (Linux):  gunicorn -w 1 --threads 8 wsgi:app
PythonAnywhere:    see pythonanywhere_wsgi.py
"""
from app import create_app

app = application = create_app()
