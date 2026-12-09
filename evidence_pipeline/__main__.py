"""Real CLI entry point: installs the audit-hook guard, then runs the command."""
import sys

from . import guard
from .cli import main

guard.install()
sys.exit(main())
