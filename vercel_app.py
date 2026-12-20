"""Vercel runs the restricted demo profile in every deployment environment."""

import os

os.environ["CONDO_PREVIEW"] = "1"

from server import app
