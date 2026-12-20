"""Flask entry point for the restricted Vercel deployment."""

import os

os.environ["CONDO_PREVIEW"] = "1"

from server import app
