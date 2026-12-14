"""Built-in actions through the runner: notify, webhook, rule.enable / rule.disable."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.context.service import ModePolicy
from app.rules.actions import ActionError
from app.rules.actions.webhook import check_url
from app.rules.model import RuleError, parse_rule
from tests.rules_helpers import registry_with_actions
from tests.rules_runtime import build_app, ev, handle, rule_text, runs

NTFY = "http://127.0.0.1:8002"


def _run_one(settings, clock, conn, then, hosts=(), extra=""):
    app = build_app(settings, clock, {"r": rule_text("r", then=then, extra=extra)}, hosts=hosts)
    handle(app, ev(subject="Hola", who="ana"))
    (row,) = runs(conn)
    return row


@respx.mock
def test_notify_posts_the_rendered_title_to_ntfy(settings, clock, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "aB3dE"}))
    then = '- notify: {title: "VIP: {{ subject }}", body: b, priority: high, tags: [star], topic: otro}'
    row = _run_one(settings, clock, conn, then)
    assert json.loads(route.calls.last.request.content) == {
        "topic": "otro",
        "title": "VIP: Hola",
        "message": "b",
        "priority": 4,
        "tags": ["star"],
    }
    assert row["status"] == "ok"
    assert row["result"]["actions"][0]["detail"] == {"ntfy_id": "aB3dE"}


@respx.mock
@pytest.mark.parametrize("bypass, pushed", [(True, True), (False, False)])
def test_notify_bypass_mode_skips_the_mode_policy(settings, clock, conn, bypass, pushed):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "q"}))
    then = f"- notify: {{title: t, bypass_mode: {str(bypass).lower()}}}"
    app = build_app(settings, clock, {"r": rule_text("r", then=then)})
    app.state.notifier.mode_policy = lambda now: ModePolicy("dnd", "max")
    handle(app, ev())
    (row,) = runs(conn)
    assert route.called is pushed
    assert row["result"]["actions"][0]["detail"] == {"ntfy_id": "q" if pushed else None}


@respx.mock
def test_notify_dry_run_posts_nothing_and_records_would_run(settings, clock, conn):
    route = respx.post(NTFY).mock(return_value=httpx.Response(200, json={"id": "x"}))
    row = _run_one(settings, clock, conn, '- notify: {title: "VIP: {{ subject }}"}', extra="dry_run: true\n")
    assert not route.called
    assert row["status"] == "dry_run"
    assert row["result"]["actions"] == [
        {"action": "notify", "params": {"title": "VIP: Hola"}, "status": "would_run"}
    ]


@respx.mock
def test_notify_failure_is_recorded_without_the_token(settings, clock, conn):
    respx.post(NTFY).mock(return_value=httpx.Response(500))
    row = _run_one(settings, clock, conn, "- notify: {title: t}")
    assert row["status"] == "error"
    assert row["result"]["actions"][0]["error"] == "ntfy answered HTTP 500"


@pytest.mark.parametrize(
    "params, message",
    [
        ("{}", "title"),
        ("{title: t, bogus: 1}", "unknown notify key 'bogus'"),
        ("{title: t, priority: urgent}", "priority"),
        ("{title: t, tags: x}", "tags"),
        ("{title: t, bypass_mode: yes please}", "bypass_mode"),
        ("{title: t, bypass_mode: '{{ x }}'}", "bypass_mode"),
        ("[a]", "mapping"),
    ],
)
def test_notify_is_validated_at_load(params, message):
    with pytest.raises(RuleError, match=message):
        parse_rule(rule_text("r", then=f"- notify: {params}"), "r.yml", registry_with_actions())


@respx.mock
def test_webhook_to_an_allowlisted_https_host_is_ok(settings, clock, conn):
    route = respx.post("https://ha.example.com/hook").mock(return_value=httpx.Response(200, text="x" * 3000))
    then = '- webhook: {url: "https://HA.example.com/hook", json: {who: "{{ who }}"}}'
    row = _run_one(settings, clock, conn, then, hosts=("ha.example.com",))
    assert row["status"] == "ok"
    assert json.loads(route.calls.last.request.content) == {"who": "ana"}
    assert row["result"]["actions"][0]["detail"] == {"status": 200, "body": "x" * 1024}


@respx.mock
@pytest.mark.parametrize(
    "url, hosts, response, error",
    [
        ("https://evil.example.org/x", ("ha.example.com",), 200, "host not allowed: evil.example.org"),
        ("http://ha.example.com/x", ("ha.example.com",), 200, "plain http only to localhost or the tailnet"),
        ("https://ha.example.com/x", ("ha.example.com",), 302, "redirect not followed"),
        ("https://ha.example.com/x", ("ha.example.com",), 503, "HTTP 503"),
    ],
)
def test_webhook_failures(settings, clock, conn, url, hosts, response, error):
    respx.route(host="ha.example.com").mock(return_value=httpx.Response(response, headers={"location": "/y"}))
    row = _run_one(settings, clock, conn, f'- webhook: {{url: "{url}"}}', hosts=hosts)
    assert row["status"] == "error"
    assert row["result"]["actions"][0]["error"] == error


@respx.mock
def test_webhook_does_not_follow_redirects(settings, clock, conn):
    respx.get("https://ha.example.com/a").mock(
        return_value=httpx.Response(302, headers={"location": "https://other.example.com/b"})
    )
    other = respx.get("https://other.example.com/b").mock(return_value=httpx.Response(200))
    row = _run_one(
        settings,
        clock,
        conn,
        '- webhook: {url: "https://ha.example.com/a", method: GET}',
        hosts=("ha.example.com",),
    )
    assert not other.called
    assert row["result"]["actions"][0]["error"] == "redirect not followed"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8123/h",
        "http://127.0.0.1/h",
        "http://[::1]/h",
        "http://pi.tail1234.ts.net/h",
        "http://100.101.102.103/h",
        "http://[fd7a:115c:a1e0::1]/h",
        "https://anything-allowlisted.example.com/h",
    ],
)
def test_check_url_accepts_tailnet_and_local_http(url):
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname
    check_url(url, (host,))


@pytest.mark.parametrize("url", ["http://100.128.0.1/h", "http://8.8.8.8/h", "http://example.com/h"])
def test_check_url_rejects_public_http(url):
    from urllib.parse import urlsplit

    with pytest.raises(ActionError, match="plain http only"):
        check_url(url, (urlsplit(url).hostname,))


@pytest.mark.parametrize("url", ["ftp://a.example.com/x", "https:///x", "not a url"])
def test_check_url_rejects_other_schemes(url):
    with pytest.raises(ActionError, match="invalid url"):
        check_url(url, ("a.example.com",))


def test_webhook_is_validated_at_load():
    reg = registry_with_actions()
    for params in ("{}", "{url: x, method: DELETE}", "{url: x, other: 1}"):
        with pytest.raises(RuleError):
            parse_rule(rule_text("r", then=f"- webhook: {params}"), "r.yml", reg)


def test_rule_disable_and_enable_edit_the_target_file(settings, clock, conn):
    files = {
        "other": "# keep me\nid: other\nenabled: true\nwhen: x.y\nthen:\n  - test.record: {}\n",
        "r": rule_text("r", then="- rule.disable: other\n  - rule.enable: missing\n  - rule.enable: other"),
    }
    app = build_app(settings, clock, files)
    handle(app, ev())
    rows = {r["rule"]: r for r in runs(conn)}
    actions = rows["r"]["result"]["actions"]
    assert [a["status"] for a in actions] == ["ok", "error", "ok"]
    assert actions[1]["error"] == "unknown or invalid rule: missing"
    assert [r.id for r in app.state.rules.current.rules if r.enabled] == ["other", "r"]
    assert (settings.rules_dir / "other.yml").read_text(encoding="utf-8").startswith("# keep me\n")


def test_rule_toggle_param_must_be_a_rule_id():
    with pytest.raises(RuleError):
        parse_rule(rule_text("r", then="- rule.disable: {a: 1}"), "r.yml", registry_with_actions())


def test_rule_toggle_literal_target_must_be_a_valid_id_at_load():
    with pytest.raises(RuleError, match="rule id"):
        parse_rule(rule_text("r", then='- rule.disable: "Bad Id"'), "r.yml", registry_with_actions())
    parse_rule(rule_text("r", then='- rule.disable: "{{ target }}"'), "r.yml", registry_with_actions())
    parse_rule(rule_text("r", then="- rule.disable: other-rule"), "r.yml", registry_with_actions())


@respx.mock
def test_webhook_reads_at_most_the_body_limit_from_the_stream(settings, clock, conn):
    pulled = []

    async def body():
        for _ in range(1000):
            pulled.append(1)
            yield b"\xc3" * 1000  # invalid utf-8 on purpose

    respx.post("https://ha.example.com/hook").mock(return_value=httpx.Response(200, content=body()))
    row = _run_one(
        settings, clock, conn, '- webhook: {url: "https://ha.example.com/hook"}', hosts=("ha.example.com",)
    )
    assert row["status"] == "ok"
    assert len(row["result"]["actions"][0]["detail"]["body"]) <= 1024
    assert len(pulled) < 10


@respx.mock
def test_webhook_truncated_multibyte_body_is_decoded_with_replacement(settings, clock, conn):
    respx.post("https://ha.example.com/hook").mock(
        return_value=httpx.Response(200, content=b"a" * 1023 + "é".encode())
    )
    row = _run_one(
        settings, clock, conn, '- webhook: {url: "https://ha.example.com/hook"}', hosts=("ha.example.com",)
    )
    assert row["result"]["actions"][0]["detail"]["body"].startswith("a" * 1023)


def test_notify_execute_rejects_an_invalid_priority_directly():
    import asyncio

    from app.rules.actions import notify

    with pytest.raises(ActionError, match="invalid priority"):
        asyncio.run(notify.execute({"title": "t", "priority": "urgent"}, None))
