"""Built-in actions. Each module exposes ``register(registry)``."""


class ActionError(Exception):
    """An action failed; ``str()`` is the short English reason stored in the run record."""
