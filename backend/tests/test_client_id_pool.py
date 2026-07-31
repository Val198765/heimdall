from app.live import client_id_pool


def test_acquire_reuses_released_ids_within_pool_range():
    ids = client_id_pool._pool_ids()
    a = client_id_pool.acquire()
    assert a in ids
    client_id_pool.release(a)

    b = client_id_pool.acquire()
    assert b == a  # lowest-free id, so releasing then reacquiring gives the same id back
    client_id_pool.release(b)


def test_acquire_gives_distinct_ids_when_multiple_checked_out_concurrently():
    checked_out = [client_id_pool.acquire() for _ in range(3)]
    try:
        assert len(set(checked_out)) == 3
        assert all(cid in client_id_pool._pool_ids() for cid in checked_out)
    finally:
        for cid in checked_out:
            client_id_pool.release(cid)


def test_acquire_raises_timeout_when_pool_exhausted(monkeypatch):
    monkeypatch.setattr(client_id_pool, "_ACQUIRE_TIMEOUT_SECONDS", 0.05)
    ids = list(client_id_pool._pool_ids())
    checked_out = [client_id_pool.acquire() for _ in ids]
    try:
        try:
            client_id_pool.acquire()
            assert False, "expected TimeoutError when the pool is fully exhausted"
        except TimeoutError:
            pass
    finally:
        for cid in checked_out:
            client_id_pool.release(cid)
