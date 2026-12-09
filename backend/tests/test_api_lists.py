import pytest


def put(client, name, values):
    return client.put(f"/api/v1/lists/{name}", json={"values": values})


def test_unknown_list_is_empty(paired_client):
    r = paired_client.get("/api/v1/lists/vip")
    assert r.status_code == 200
    assert r.json() == {"name": "vip", "values": []}
    assert paired_client.get("/api/v1/lists").json() == {"lists": []}


def test_put_then_get_round_trips_trimmed_deduped_sorted(paired_client):
    r = put(paired_client, "vip", ["  zoe@example.com ", "ana@example.com", "zoe@example.com"])
    assert r.status_code == 200
    expected = {"name": "vip", "values": ["ana@example.com", "zoe@example.com"]}
    assert r.json() == expected
    assert paired_client.get("/api/v1/lists/vip").json() == expected


def test_put_replaces_the_whole_list(paired_client):
    put(paired_client, "vip", ["a", "b"])
    assert put(paired_client, "vip", ["c"]).json()["values"] == ["c"]
    assert put(paired_client, "vip", []).json()["values"] == []
    assert paired_client.get("/api/v1/lists").json() == {"lists": []}


def test_lists_index_sorted_with_counts(paired_client):
    put(paired_client, "work", ["x"])
    put(paired_client, "vip", ["a", "b"])
    assert paired_client.get("/api/v1/lists").json() == {
        "lists": [{"name": "vip", "count": 2}, {"name": "work", "count": 1}]
    }


@pytest.mark.parametrize("name", ["Vip", "-vip", "a" * 33, "v.ip", "vi%20p"])
def test_invalid_name_is_422(paired_client, name):
    assert put(paired_client, name, ["a"]).status_code == 422
    assert paired_client.get(f"/api/v1/lists/{name}").status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"values": ["   "]},
        {"values": [""]},
        {"values": ["x" * 257]},
        {"values": "a"},
        {},
        {"values": [], "x": 1},
    ],
)
def test_invalid_values_are_422_and_keep_the_old_list(paired_client, body):
    put(paired_client, "vip", ["keep"])
    assert paired_client.put("/api/v1/lists/vip", json=body).status_code == 422
    assert paired_client.get("/api/v1/lists/vip").json()["values"] == ["keep"]


def test_limit_5000_values(paired_client):
    assert put(paired_client, "big", [f"v{i}" for i in range(5000)]).status_code == 200
    assert paired_client.get("/api/v1/lists/big").json()["values"][0] == "v0"
    r = put(paired_client, "big2", [f"v{i}" for i in range(5001)])
    assert r.status_code == 422
    assert paired_client.get("/api/v1/lists/big2").json()["values"] == []


def test_5000_duplicates_collapse_to_one_value(paired_client):
    assert put(paired_client, "dup", ["a"] * 5000).json()["values"] == ["a"]


def test_put_is_atomic(paired_client, conn, monkeypatch):
    put(paired_client, "vip", ["keep"])
    conn.execute(
        "CREATE TRIGGER boom BEFORE INSERT ON lists WHEN NEW.value='bad' "
        "BEGIN SELECT RAISE(ABORT,'boom'); END"
    )
    with pytest.raises(Exception):  # noqa: B017, PT011  (the unhandled error surfaces through TestClient)
        put(paired_client, "vip", ["ok", "bad"])
    assert paired_client.get("/api/v1/lists/vip").json()["values"] == ["keep"]
