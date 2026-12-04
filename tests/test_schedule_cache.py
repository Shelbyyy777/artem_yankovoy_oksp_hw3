from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from tests.conftest import PASSWORD

QUERY = dict(service_id=1, specialist_id=1, from_at="2026-10-05T00:00:00", to_at="2026-10-06T00:00:00")


def read(client, **changes):
    r = client.get("/api/slots", params={k: v for k, v in {**QUERY, **changes}.items() if v is not None})
    assert r.status_code == 200
    return r


def assert_cache(r, value, queries):
    assert r.headers["X-Slots-Cache"] == value
    assert int(r.headers["X-DB-Queries"]) == queries


def test_cache_key_and_empty_page(authorized_client, monkeypatch):
    client = authorized_client
    first = read(client)
    if first.headers["X-Slots-Cache"] == "OFF":
        pytest.skip("SLOTS_REDIS_URL не задан")
    assert_cache(first, "MISS", 3)
    repeat = read(client)
    assert_cache(repeat, "HIT", 0)
    assert repeat.json() == first.json()
    alternate = read(client, specialist_id=2)
    assert_cache(alternate, "MISS", 3)
    assert alternate.json() != first.json()
    different_date = read(client, from_at="2026-10-06T00:00:00", to_at="2026-10-08T00:00:00")
    assert_cache(different_date, "MISS", 3)
    assert different_date.json() != first.json()
    alternate_service = read(client, service_id=2)
    assert_cache(alternate_service, "MISS", 3)
    assert alternate_service.json() != first.json()
    empty = read(client, page=999).json()
    assert empty["total"] == first.json()["total"] and empty["items"] == []


def test_cache_invalidation_and_parallel_booking(authorized_client):
    client = authorized_client
    initial = read(client)
    if initial.headers["X-Slots-Cache"] == "OFF":
        pytest.skip("SLOTS_REDIS_URL не задан")
    assert_cache(read(client), "HIT", 0)
    assert_cache(read(client, specialist_id=None), "MISS", 2)
    unaffected = read(client, specialist_id=2).json()
    other = client.post("/api/login", json={"username": "other", "password": PASSWORD})
    assert other.status_code == 200
    second_cookie = other.cookies.get("artem_yankovoy_session")
    first = client.post("/api/login", json={"username": "demo", "password": PASSWORD})
    first_cookie = first.cookies.get("artem_yankovoy_session")
    slot_id = initial.json()["items"][0]["id"]
    barrier = Barrier(2)

    def book(cookie):
        barrier.wait()
        return client.post("/api/appointments",
                           headers={"Cookie": "artem_yankovoy_session=" + cookie},
                           json={"slot_id": slot_id, "service_id": 1, "client_name": "Проверка кеша"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(book, [first_cookie, second_cookie]))
    assert sorted(r.status_code for r in results) == [201, 409]
    winner = next(r.json() for r in results if r.status_code == 201)
    busy = read(client)
    assert_cache(busy, "MISS", 3)
    assert slot_id not in {x["id"] for x in busy.json()["items"]}
    global_busy = read(client, specialist_id=None)
    assert_cache(global_busy, "MISS", 2)
    assert slot_id not in {x["id"] for x in global_busy.json()["items"]}
    still = read(client, specialist_id=2)
    assert_cache(still, "HIT", 0)
    assert still.json() == unaffected

    owner_cookie = first_cookie if winner["user"]["username"] == "demo" else second_cookie
    cancelled = client.post(f"/api/appointments/{winner['id']}/cancel",
                            headers={"Cookie": "artem_yankovoy_session=" + owner_cookie})
    assert cancelled.status_code == 200
    free = read(client)
    assert_cache(free, "MISS", 3)
    assert free.json() == initial.json()
