"""Offline odds substitute for controlled end-to-end tests only.

Loaded only when a test process explicitly points PYTHONPATH at this directory.
It has no network client and ignores the supplied key without logging it.
"""
import time


class ParlayAPI:
    def __init__(self, api_key, timeout=30):
        self.last_quota = {"requests_used": 0, "requests_remaining": 10000}

    def odds(self, sport, **kwargs):
        time.sleep(1)
        self.last_quota = {
            "requests_used": self.last_quota["requests_used"] + 1,
            "requests_remaining": self.last_quota["requests_remaining"] - 1,
        }
        return []
