"""
Development entry point.

Loads environment variables from a .env file when python-dotenv is installed.
Copy .env.example to .env, then set SECRET_KEY before running.

Do not use this script in production. Use a production WSGI server instead.
"""
import os

# Load .env file if python-dotenv is installed.
# This is a convenience for local development; .env is git-ignored.
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run()
