"""Point d'entrée WSGI de l'application opérationnelle (gunicorn wsgi:app)."""
from yfood import create_app

app = create_app()
