"""Plugin registry: triggers, condition operators/keys, context providers, actions and scheduled jobs."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.bus import EVENT_TYPE_RE, Event
from app.rules.model import RuleError
from app.timeutil import MADRID

if TYPE_CHECKING:
    import httpx

    from app.bus import EventBus
    from app.config import Settings
    from app.db import ConnectionPool
    from app.notifier import Notifier
    from app.rules.loader import RuleWriter
    from app.rules.model import Rule

TriggerValidator = Callable[[Mapping[str, Any]], Mapping[str, Any]]
TriggerMatcher = Callable[[Event, Mapping[str, Any], str], bool]
ConditionCompiler = Callable[[Any], Callable[[Any, "EvalContext"], bool]]
ConditionKeyCompiler = Callable[[Any], Callable[["EvalContext"], bool]]
ContextProvider = Callable[[datetime], Awaitable[Any]]
ActionValidator = Callable[[Any], Any]
ActionExecutor = Callable[[Any, "ActionContext"], Awaitable[Mapping[str, Any]]]
JobRunner = Callable[["JobContext"], Awaitable[None]]

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_JOB_ID_RE = re.compile(r"^[a-z][a-z0-9_]*:[a-z0-9_-]+$")
_RESERVED_KEYS = frozenset({"all", "any", "not"})
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MIN_EVERY_S = 60


@dataclass(frozen=True)
class EvalContext:
    lists: Mapping[str, frozenset[str]]  # casefolded values
    now: datetime  # Europe/Madrid
    extras: Mapping[str, Any]  # filled by registered context providers, keyed by provider name


@dataclass(frozen=True)
class JobContext:
    now: datetime  # Europe/Madrid
    settings: Settings
    pool: ConnectionPool
    bus: EventBus
    notifier: Notifier
    http: httpx.AsyncClient
    db_slot: Callable[[], Any] | None = None  # async context manager factory: api.deps.db_slot(app)
    services: Mapping[str, Any] = field(default_factory=dict)  # e.g. {"calendar": CalendarService}


@dataclass(frozen=True)
class ActionContext:
    event: Event
    rule: Rule
    now: datetime
    settings: Settings
    notifier: Notifier
    http: httpx.AsyncClient
    rule_writer: RuleWriter  # rule.enable/disable
    pool: ConnectionPool | None = None
    db_slot: Callable[[], Any] | None = None  # async context manager factory: api.deps.db_slot(app)
    services: Mapping[str, Any] = field(default_factory=dict)  # e.g. {"email": EmailService}


@dataclass(frozen=True)
class TriggerSpec:
    name: str
    validate: TriggerValidator | None
    match: TriggerMatcher | None


@dataclass(frozen=True)
class ActionSpec:
    name: str
    validate: ActionValidator
    execute: ActionExecutor
    timeout_s: float


@dataclass(frozen=True)
class JobSpec:
    job_id: str
    run: JobRunner
    cron: str | None
    every_s: int | None
    catch_up: bool


def validate_cron(expr: str, timezone: ZoneInfo) -> None:
    """Check a 5-field crontab expression with day names only. Raises ValueError."""
    from apscheduler.triggers.cron import CronTrigger

    if not isinstance(expr, str):
        raise ValueError("cron must be a string")
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron must have 5 fields (minute hour day month day_of_week)")
    for part in fields[4].split(","):
        for token in part.split("/")[0].split("-"):
            if token != "*" and token.lower() not in DAY_NAMES:
                raise ValueError(f"invalid day_of_week {token!r}: use mon..sun (numbers are not accepted)")
    dom, dow = fields[2], fields[4]
    if dom != "*" and dow != "*":
        raise ValueError(
            "a restricted day-of-month combined with a restricted day-of-week is not supported "
            "(crontab ORs them, this scheduler ANDs them): use one of the two"
        )
    if dow.startswith("*/"):
        raise ValueError("a step on '*' in day_of_week is not supported: list the days, e.g. mon,wed,fri")
    try:
        CronTrigger.from_crontab(expr, timezone=timezone)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"invalid cron {expr!r}: {exc}") from None


class Registry:
    def __init__(self) -> None:
        self._triggers: dict[str, TriggerSpec] = {}
        self._operators: dict[str, ConditionCompiler] = {}
        self._condition_keys: dict[str, ConditionKeyCompiler] = {}
        self._contexts: dict[str, ContextProvider] = {}
        self._actions: dict[str, ActionSpec] = {}
        self._jobs: dict[str, JobSpec] = {}

    # --- registration -------------------------------------------------------------------------------

    @staticmethod
    def _check_name(kind: str, name: str, *, dotted: bool = True) -> None:
        ok = isinstance(name, str) and (
            _IDENT_RE.fullmatch(name) is not None or (dotted and EVENT_TYPE_RE.fullmatch(name) is not None)
        )
        if not ok:
            raise ValueError(f"invalid {kind} name {name!r}")

    def register_trigger(
        self, name: str, validate: TriggerValidator | None = None, match: TriggerMatcher | None = None
    ) -> None:
        self._check_name("trigger", name)
        if name in self._triggers:
            raise ValueError(f"trigger {name!r} already registered")
        self._triggers[name] = TriggerSpec(name, validate, match)

    def register_condition(self, op: str, compile: ConditionCompiler) -> None:
        self._check_name("operator", op, dotted=False)
        if op in self._operators:
            raise ValueError(f"operator {op!r} already registered")
        self._operators[op] = compile

    def register_condition_key(self, key: str, compile: ConditionKeyCompiler) -> None:
        if key in _RESERVED_KEYS:
            raise ValueError(f"condition key {key!r} is reserved")
        if "." in key:
            raise ValueError(f"condition key {key!r} must not contain '.'")
        self._check_name("condition key", key, dotted=False)
        if key in self._condition_keys:
            raise ValueError(f"condition key {key!r} already registered")
        self._condition_keys[key] = compile

    def register_context(self, name: str, provider: ContextProvider) -> None:
        self._check_name("context", name, dotted=False)
        if name in self._contexts:
            raise ValueError(f"context provider {name!r} already registered")
        self._contexts[name] = provider

    def register_action(
        self, name: str, validate: ActionValidator, execute: ActionExecutor, timeout_s: float = 10.0
    ) -> None:
        self._check_name("action", name)
        if name in self._actions:
            raise ValueError(f"action {name!r} already registered")
        self._actions[name] = ActionSpec(name, validate, execute, timeout_s)

    def register_job(
        self,
        job_id: str,
        run: JobRunner,
        *,
        cron: str | None = None,
        every_s: int | None = None,
        catch_up: bool = True,
    ) -> None:
        if not isinstance(job_id, str) or _JOB_ID_RE.fullmatch(job_id) is None:
            raise ValueError(f"invalid job id {job_id!r}")
        if job_id.startswith("rule:"):
            raise ValueError("the 'rule:' job id prefix is reserved")
        if (cron is None) == (every_s is None):
            raise ValueError("a job needs exactly one of cron or every_s")
        if cron is not None:
            validate_cron(cron, MADRID)
        else:
            if isinstance(every_s, bool) or not isinstance(every_s, int) or every_s < MIN_EVERY_S:
                raise ValueError(f"every_s must be an integer >= {MIN_EVERY_S}")
        if job_id in self._jobs:
            raise ValueError(f"job {job_id!r} already registered")
        self._jobs[job_id] = JobSpec(job_id, run, cron, every_s, catch_up)

    # --- lookup -------------------------------------------------------------------------------------

    def get_trigger(self, name: str) -> TriggerSpec | None:
        return self._triggers.get(name)

    def get_operator(self, op: str) -> ConditionCompiler | None:
        return self._operators.get(op)

    def get_condition_key(self, key: str) -> ConditionKeyCompiler | None:
        return self._condition_keys.get(key)

    def get_action(self, name: str) -> ActionSpec | None:
        return self._actions.get(name)

    def replace_action(self, name: str, **changes: Any) -> None:
        """Replace fields (e.g. ``timeout_s``) of an already registered action."""
        spec = self._actions.get(name)
        if spec is None:
            raise ValueError(f"action {name!r} is not registered")
        self._actions[name] = replace(spec, **changes)

    @property
    def actions(self) -> Mapping[str, ActionSpec]:
        return dict(self._actions)

    @property
    def contexts(self) -> Mapping[str, ContextProvider]:
        return dict(self._contexts)

    @property
    def jobs(self) -> Mapping[str, JobSpec]:
        return dict(self._jobs)


# --- schedule trigger ------------------------------------------------------------------------------


def _validate_schedule(params: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(params, Mapping):
        raise RuleError("schedule needs a mapping with 'cron'")
    unknown = sorted(set(params) - {"cron", "timezone"})
    if unknown:
        raise RuleError(f"unknown schedule key {unknown[0]!r}")
    if "cron" not in params:
        raise RuleError("schedule needs 'cron'")
    tz_name = params.get("timezone", "Europe/Madrid")
    try:
        if not isinstance(tz_name, str):
            raise ValueError
        tz = ZoneInfo(tz_name)
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError subclass
        raise RuleError(f"invalid timezone {tz_name!r}") from None
    try:
        validate_cron(params["cron"], tz)
    except ValueError as exc:
        raise RuleError(str(exc)) from None
    return {"cron": params["cron"], "timezone": tz_name}


def _match_schedule(event: Event, params: Mapping[str, Any], rule_id: str) -> bool:
    return event.type == "schedule" and event.data.get("rule_id") == rule_id


def default_registry() -> Registry:
    """Registry with the built-in triggers, operators, condition keys, actions and jobs."""
    from app.rules import conditions
    from app.rules.actions import notify, rule_toggle, webhook

    registry = Registry()
    registry.register_trigger("schedule", _validate_schedule, _match_schedule)
    conditions.register_builtins(registry)
    notify.register(registry)
    webhook.register(registry)
    rule_toggle.register(registry)
    from app import builtin_jobs

    builtin_jobs.register(registry)
    # --- feature plugins: call <module>.register(registry) here ---
    from app.mail import plugin as mail_plugin

    mail_plugin.register(registry)
    from app.agenda import plugin as agenda_plugin

    agenda_plugin.register(registry)
    from app.search import plugin as search_plugin

    search_plugin.register(registry)
    from app.context import plugin as context_plugin

    context_plugin.register(registry)
    return registry
