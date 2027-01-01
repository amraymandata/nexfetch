"""Thin PyInstaller bootstrap delegating to app.cli.main."""

from app.cli import main

if __name__ == "__main__":
    main()
