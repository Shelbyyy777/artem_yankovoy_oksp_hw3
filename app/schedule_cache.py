"""Кеш сетки свободных слотов. PostgreSQL остаётся источником данных."""
import json
import logging
import os
from threading import RLock
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from redis import Redis
from redis.exceptions import RedisError


class ScheduleCache:
    def __init__(self, schema: str):
        url = os.getenv("SLOTS_REDIS_URL")
        self.redis = Redis.from_url(url, decode_responses=True, socket_timeout=0.2,
                                   socket_connect_timeout=0.2) if url and url != "off" else None
        self.prefix = f"{schema}:slots:{uuid4().hex[:12]}"
        self.ttl = int(os.getenv("SLOTS_CACHE_TTL", "120"))
        if self.ttl <= 0:
            raise ValueError("SLOTS_CACHE_TTL должен быть больше нуля")
        self.versions = {}
        self.lock = RLock()

    def _disable(self):
        logging.getLogger(__name__).warning("Redis недоступен: расписание читается из PostgreSQL")
        self.redis = None

    def lookup(self, specialist, service, start, end, page, size):
        with self.lock:
            if self.redis is None:
                return None, None
            scope = specialist if specialist is not None else "all"
            version = self.versions.get(scope, 0)
            tail = f"sp={scope}:svc={service}:from={start.isoformat()}:to={end.isoformat()}:p={page}:n={size}"
            key = f"{self.prefix}:{tail}:v={version}"
            try:
                data = self.redis.get(key)
                return (scope, version, key), (json.loads(data) if data is not None else None)
            except RedisError:
                self._disable()
                return None, None

    def save(self, token, body):
        if token is None:
            return
        scope, version, key = token
        with self.lock:
            if self.redis is None or self.versions.get(scope, 0) != version:
                return
            try:
                self.redis.set(key, json.dumps(jsonable_encoder(body), ensure_ascii=False), ex=self.ttl)
            except RedisError:
                self._disable()

    def commit(self, db, specialist_id):
        # Меняем поколения только после COMMIT. В старое поколение запись больше не читается.
        with self.lock:
            db.commit()
            if self.redis is not None:
                for scope in (specialist_id, "all"):
                    self.versions[scope] = self.versions.get(scope, 0) + 1
