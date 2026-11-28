"""Production WSGI import target; configuration errors fail at server startup."""

from .deployment import create_application

application = create_application()
