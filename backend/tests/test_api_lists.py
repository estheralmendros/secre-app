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


# --- patterns list: every value must be a valid regex (specs/email-triage/prd.md) -------------------


def test_invalid_pattern_is_rejected_and_nothing_is_written(paired_client):
    put(paired_client, "patterns", ["old"])
    r = put(paired_client, "patterns", ["ok", "(unclosed"])
    assert r.status_code == 422
    assert r.json() == {
        "error": {
            "code": "VALIDATION_ERROR",
            "message": "Patrón no válido en la posición 1: «(unclosed»",
            "details": {"fields": {"values.1": "expresión regular no válida"}},
        }
    }
    assert paired_client.get("/api/v1/lists/patterns").json()["values"] == ["old"]


def test_first_pattern_position_is_zero(paired_client):
    r = put(paired_client, "patterns", ["(unclosed"])
    assert r.status_code == 422
    assert list(r.json()["error"]["details"]["fields"]) == ["values.0"]


def test_valid_patterns_are_stored_as_given_not_casefolded(paired_client):
    values = [r"^\S+@promo\.", "Oferta|DESCUENTO"]
    r = put(paired_client, "patterns", values)
    assert r.status_code == 200
    assert r.json()["values"] == sorted(values)
    assert paired_client.get("/api/v1/lists/patterns").json()["values"] == sorted(values)


def test_other_lists_accept_anything(paired_client):
    assert put(paired_client, "vip", ["(x"]).status_code == 200
    assert put(paired_client, "muted", ["(x"]).status_code == 200


def test_pattern_longer_than_the_regex_limit_is_rejected(paired_client, monkeypatch):
    from app.rules import conditions

    monkeypatch.setattr(conditions, "REGEX_MAX_LEN", 5)
    r = put(paired_client, "patterns", ["abcdef"])
    assert r.status_code == 422
    assert r.json()["error"]["details"]["fields"] == {"values.0": "expresión regular no válida"}
    assert put(paired_client, "patterns", ["abcde"]).status_code == 200


# --- S3: POST /lists/{name}/values (atomic add/remove) ---------------------------------------------------


def change(client, name, **body):
    return client.post(f"/api/v1/lists/{name}/values", json=body)


def test_post_add_to_empty_list_creates_it(paired_client):
    r = change(paired_client, "muted", add=["ana@ruiz.es"])
    assert r.status_code == 200
    assert r.json() == {"name": "muted", "values": ["ana@ruiz.es"], "added": ["ana@ruiz.es"], "removed": []}
    assert paired_client.get("/api/v1/lists/muted").json()["values"] == ["ana@ruiz.es"]


def test_post_add_and_remove_together_report_real_changes(paired_client):
    put(paired_client, "muted", ["ruiz.es", "spam.com"])
    r = change(paired_client, "muted", add=["ana@ruiz.es"], remove=["ruiz.es"])
    assert r.json() == {
        "name": "muted",
        "values": ["ana@ruiz.es", "spam.com"],
        "added": ["ana@ruiz.es"],
        "removed": ["ruiz.es"],
    }


def test_post_is_idempotent(paired_client):
    put(paired_client, "vip", ["a"])
    r = change(paired_client, "vip", add=["a"], remove=["missing"])
    assert r.status_code == 200
    assert r.json() == {"name": "vip", "values": ["a"], "added": [], "removed": []}


def test_post_touches_lists_only_when_something_changed(app, paired_client, monkeypatch):
    touched = []
    monkeypatch.setattr(app.state.changes, "touch", lambda *t: touched.append(t))
    change(paired_client, "vip", add=["a"])
    assert touched == [("lists",)]
    change(paired_client, "vip", add=["a"])  # already there: nothing added or removed
    assert touched == [("lists",)]


def test_post_strips_values_and_dedupes_added(paired_client):
    r = change(paired_client, "vip", add=[" a ", "a"])
    assert r.json()["added"] == ["a"] and r.json()["values"] == ["a"]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, None),
        ({"add": [], "remove": []}, None),
        ({"add": ["a"], "remove": ["a"]}, "add"),
        ({"add": [""]}, None),
        ({"add": ["x" * 257]}, None),
        ({"add": ["a"] * 101}, None),
        ({"remove": ["a"] * 101}, None),
        ({"add": ["a"], "x": 1}, None),
    ],
)
def test_post_validation_is_422(paired_client, body, field):
    put(paired_client, "vip", ["keep"])
    r = paired_client.post("/api/v1/lists/vip/values", json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    if field:
        assert field in r.json()["error"]["details"]["fields"]
    assert paired_client.get("/api/v1/lists/vip").json()["values"] == ["keep"]


def test_post_invalid_name_is_422(paired_client):
    assert change(paired_client, "Vip", add=["a"]).status_code == 422


def test_post_invalid_pattern_reports_add_index_and_put_keeps_values_key(paired_client):
    put(paired_client, "patterns", ["old"])
    r = change(paired_client, "patterns", add=["ok", "(unclosed"], remove=["old"])
    assert r.status_code == 422
    assert r.json()["error"]["details"]["fields"] == {"add.1": "expresión regular no válida"}
    assert paired_client.get("/api/v1/lists/patterns").json()["values"] == ["old"]
    assert list(put(paired_client, "patterns", ["(x"]).json()["error"]["details"]["fields"]) == ["values.0"]


def test_post_remove_is_not_pattern_checked(paired_client):
    put(paired_client, "patterns", ["old"])
    assert change(paired_client, "patterns", remove=["(unclosed"]).status_code == 200


def test_post_cap_overflow_is_422_and_writes_nothing(paired_client):
    values = [f"v{i}" for i in range(5000)]
    put(paired_client, "big", values)
    r = change(paired_client, "big", add=["new"], remove=["v0"])
    assert r.status_code == 200  # 5000 - 1 + 1
    r = change(paired_client, "big", add=["n1", "n2"])
    assert r.status_code == 422 and "add" in r.json()["error"]["details"]["fields"]
    got = paired_client.get("/api/v1/lists/big").json()["values"]
    assert len(got) == 5000 and "n1" not in got and "new" in got and "v0" not in got
