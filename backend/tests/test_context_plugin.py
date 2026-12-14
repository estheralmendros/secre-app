"""Context provider and plugin (specs/phone-signals/prd2.md section 1.2)."""

import asyncio
import logging
from types import SimpleNamespace

from app.context import plugin
from app.context.plugin import UNKNOWN_VARS, context_vars, register, register_provider
from app.rules.registry import Registry
from app.rules.templates import build_context, compile_params, render_params
from tests.conftest import DEFAULT_NOW
from tests.rules_helpers import event, make_rule


class GoodService:
    def snapshot(self, now):
        return SimpleNamespace(as_vars=lambda: {"mode": "casa", "location": None, "network": "casa"})


class BrokenService:
    def snapshot(self, now):
        raise RuntimeError("boom")


def test_unknown_vars_shape():
    assert UNKNOWN_VARS == {"mode": None, "location": None, "network": None}


def test_context_vars_reads_the_snapshot():
    assert context_vars(GoodService(), DEFAULT_NOW) == {"mode": "casa", "location": None, "network": "casa"}


def test_failing_snapshot_gives_unknown_vars_and_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        out = context_vars(BrokenService(), DEFAULT_NOW)
    assert out == UNKNOWN_VARS
    assert out is not UNKNOWN_VARS  # callers may mutate their copy
    assert any("context provider failed: RuntimeError: boom" in r.getMessage() for r in caplog.records)


def test_template_with_fallback_does_not_raise():
    r = make_rule()
    extras = {"context": context_vars(BrokenService(), DEFAULT_NOW)}
    c = build_context(event(), r, DEFAULT_NOW, extras)
    assert render_params(compile_params("[{{ context.mode }}]"), c) == "[None]"


def test_register_provider_registers_once():
    reg = Registry()
    register_provider(reg, GoodService())
    assert "context" in reg.contexts
    register_provider(reg, BrokenService())  # already there: skipped, no ValueError
    assert asyncio.run(reg.contexts["context"](DEFAULT_NOW))["mode"] == "casa"


def test_provider_is_total():
    reg = Registry()
    register_provider(reg, BrokenService())
    assert asyncio.run(reg.contexts["context"](DEFAULT_NOW)) == UNKNOWN_VARS


def test_register_adds_the_condition_key():
    reg = Registry()
    register(reg)
    assert reg.get_condition_key("context") is not None


def test_module_exports():
    assert plugin.UNKNOWN_VARS is UNKNOWN_VARS
