"""횟수 제한(고정 창). 요청마다 먼저 1을 더하고, 더한 뒤 값이 상한 이하일 때만 통과한다."""
import time
from datetime import datetime, timezone

from django.db import connection

from . import keys
from .models import RateBucket


def hit(scope, value, maximum, seconds, now=None):
    now = int(now if now is not None else time.time())
    bucket = keys.scoped_key("limit", scope, value, now // seconds)
    expires = datetime.fromtimestamp(now + seconds * 2, tz=timezone.utc)
    table = connection.ops.quote_name(RateBucket._meta.db_table)
    with connection.cursor() as cursor:
        # 한 문장으로 더해야 동시에 들어온 요청이 상한을 넘겨 통과하지 못한다.
        cursor.execute(
            f"INSERT INTO {table} (bucket, hits, expires) VALUES (%s, 1, %s) "
            "ON DUPLICATE KEY UPDATE hits = hits + 1",
            [bucket, expires.replace(tzinfo=None)],
        )
        cursor.execute(f"SELECT hits FROM {table} WHERE bucket = %s", [bucket])
        row = cursor.fetchone()
    return bool(row) and int(row[0]) <= maximum


def count(scope, value, seconds, now=None):
    """지금 창에서 이미 센 횟수(읽기만 한다. 더하지 않는다). hit()과 같은 통을 본다."""
    now = int(now if now is not None else time.time())
    bucket = keys.scoped_key("limit", scope, value, now // seconds)
    row = RateBucket.objects.filter(bucket=bucket).values_list("hits", flat=True).first()
    return int(row or 0)
