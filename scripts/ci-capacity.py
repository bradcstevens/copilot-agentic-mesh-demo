"""Validate the CI model capacity and emit its GitHub environment assignment."""

import os
import re
import sys


capacity = (
    os.environ.get("REQUESTED_MODEL_CAPACITY", "")
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    else os.environ["AZURE_AI_MODEL_CAPACITY"]
)
if not re.fullmatch(r"(?:[1-9][0-9]?|100)", capacity):
    sys.exit("Model capacity must be an integer from 1 to 100, without signs or whitespace.")
print(f"AZURE_AI_MODEL_CAPACITY={capacity}")
