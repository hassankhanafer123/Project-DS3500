import json
import logging

import fakeredis

logger = logging.getLogger(__name__)


class StockCache:
    """Caches API responses and analysis results so repeat requests skip SQLite/Yahoo."""

    def __init__(self, ttl=300):
        self.client = fakeredis.FakeRedis(decode_responses=True)
        self.ttl = ttl

    def make_key(self, name, **params):
        """Build a stable key such as 'stocks:limit=10:sector=Energy'."""
        parts = [f"{k}={params[k]}" for k in sorted(params)]
        return ":".join([name, *parts])

    def get(self, key):
        """Return the cached value, or None."""
        cached = self.client.get(key)
        if cached is None:
            logger.debug("Cache MISS: %s", key)
            return None
        logger.debug("Cache HIT: %s", key)
        return json.loads(cached)

    def set(self, key, value):
        """Cache a JSON-serializable value for ttl seconds."""
        self.client.set(key, json.dumps(value), ex=self.ttl)

    def invalidate(self):
        """Remove all cached entries (called whenever stored data changes)."""
        self.client.flushdb()
        logger.debug("Invalidated stock cache")
