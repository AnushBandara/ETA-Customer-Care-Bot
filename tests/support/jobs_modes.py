"""Constants shared by the test worker app (tests/support/jobs_app.py) and its tests.

Kept apart so tests never import jobs_app, which replaces a real job handler when loaded.
"""

QUICK, HOLD, HANG_FIRST = 0, 1, 2
HOLD_SECONDS = 0.5
KIND = "profile_fetch"
