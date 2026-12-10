import os

# core.config.Settings requires these at import time. Point the database at
# nothing, briefly, so no test can reach a real cluster by accident.
os.environ.setdefault("MONGODB_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=100")
os.environ.setdefault("SHARED_SECRET_KEY", "test-secret-not-the-real-one")
# The mood screen is off in the app for now (core/access.MOOD_SCREEN_ON); its tests run with it on.
os.environ.setdefault("GLP1_MOOD_SCREEN", "on")
