"""
Allows running the app as `python -m samclips ...` (same as the `samclips` command).
"""

from samclips.cli import app

# Hand control to the Typer CLI when this module is executed directly
if __name__ == "__main__":
    app()
