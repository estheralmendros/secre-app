"""Sandboxed Jinja templates: compiled at load, rendered at run (prd2 section 1)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from jinja2 import StrictUndefined, Template, TemplateSyntaxError
from jinja2.exceptions import SecurityError
from jinja2.sandbox import SandboxedEnvironment

from app.bus import Event
from app.rules.model import RuleError

if TYPE_CHECKING:
    from app.rules.model import Rule

MAX_RENDERED_CHARS = 4096

MAX_EXPONENT = 1000


class _LimitedEnvironment(SandboxedEnvironment):
    """Sandbox that also refuses ``*`` / ``**`` results that would allocate too much."""

    intercepted_binops = frozenset({"*", "**"})

    def call_binop(self, context, operator, left, right):
        if operator == "*":
            for seq, n in ((left, right), (right, left)):
                if isinstance(seq, str | bytes | list | tuple) and isinstance(n, int):
                    if len(seq) * max(n, 0) > MAX_RENDERED_CHARS:
                        raise SecurityError("result of '*' is too large")
        elif operator == "**":
            if isinstance(right, int | float) and abs(right) > MAX_EXPONENT:
                raise SecurityError("exponent is too large")
        return super().call_binop(context, operator, left, right)


_env = _LimitedEnvironment(undefined=StrictUndefined, autoescape=False)


class TemplateError(Exception):
    """Rendering failed; ``str()`` is the user-facing text, e.g. ``template error: 'x' is undefined``."""


def compile_params(params: Any, path: str = "") -> Any:
    """Return a tree mirroring ``params`` with every string replaced by a compiled template."""
    if isinstance(params, str):
        try:
            return _env.from_string(params)
        except TemplateSyntaxError as exc:
            raise RuleError(f"template syntax error: {exc.message}", path or None) from None
    if isinstance(params, Mapping):
        return {k: compile_params(v, f"{path}.{k}" if path else str(k)) for k, v in params.items()}
    if isinstance(params, list | tuple):
        return [compile_params(v, f"{path}.{i}" if path else str(i)) for i, v in enumerate(params)]
    return params


def build_context(
    event: Event, rule: Rule, now: datetime, extras: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    ctx: dict[str, Any] = dict(event.data)
    ctx.update(extras or {})  # provider values shadow event data of the same name
    ctx["event"] = event.to_json()
    ctx["now"] = now
    ctx["rule"] = {"id": rule.id, "description": rule.description}
    return ctx


def _render(node: Any, ctx: Mapping[str, Any]) -> Any:
    if isinstance(node, Template):
        return node.render(ctx)[:MAX_RENDERED_CHARS]
    if isinstance(node, Mapping):
        return {k: _render(v, ctx) for k, v in node.items()}
    if isinstance(node, list):
        return [_render(v, ctx) for v in node]
    return node


def render_params(compiled: Any, ctx: Mapping[str, Any]) -> Any:
    """Render a ``compile_params`` tree. Raises TemplateError("template error: ...")."""
    try:
        return _render(compiled, ctx)
    except Exception as exc:  # UndefinedError, SecurityError, TypeError from filters, ...
        raise TemplateError(f"template error: {exc}") from None
