"""Entry point: `python -m emporio` starts the chat; `python -m emporio --audit` checks the data."""

import sys

from emporio.cli import main

sys.exit(main())
