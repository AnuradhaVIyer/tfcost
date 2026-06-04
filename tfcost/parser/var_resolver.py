"""Resolves Terraform variable references to concrete values."""

import re
from typing import Any

from rich.console import Console

console = Console(stderr=True)

# Matches ${var.foo}, var.foo, local.foo
_VAR_RE = re.compile(r'\$\{var\.(\w+)\}|^var\.(\w+)$')
_LOCAL_RE = re.compile(r'\$\{local\.(\w+)\}|^local\.(\w+)$')


class VarResolver:
    """Resolves var.x and local.x references from parsed TF context."""

    def __init__(self, parsed: dict[str, Any]) -> None:
        self._vars: dict[str, Any] = parsed.get("variables", {})
        self._var_values: dict[str, Any] = parsed.get("var_values", {})
        self._locals: dict[str, Any] = parsed.get("locals", {})
        self.assumptions: list[str] = []

    def resolve(self, value: Any, resource_id: str = "") -> Any:
        """Resolve a single value. Returns concrete value or documented default."""
        if isinstance(value, str):
            return self._resolve_str(value, resource_id)
        if isinstance(value, list):
            return [self.resolve(v, resource_id) for v in value]
        if isinstance(value, dict):
            return {k: self.resolve(v, resource_id) for k, v in value.items()}
        return value

    def _resolve_str(self, value: str, resource_id: str) -> Any:
        value = _strip_quotes(value)

        # var.x reference
        m = _VAR_RE.search(value)
        if m:
            vname = m.group(1) or m.group(2)
            return self._lookup_var(vname, resource_id)

        # local.x reference
        m = _LOCAL_RE.search(value)
        if m:
            lname = m.group(1) or m.group(2)
            if lname in self._locals:
                return self._locals[lname]
            self._flag_assumption(resource_id, f"local.{lname}", None)
            return None

        # Inline interpolation: "prefix-${var.env}-suffix"
        def replace_var(match: re.Match) -> str:
            vname = match.group(1)
            resolved = self._lookup_var(vname, resource_id)
            return str(resolved) if resolved is not None else match.group(0)

        resolved = re.sub(r'\$\{var\.(\w+)\}', replace_var, value)
        return _strip_quotes(resolved)

    def _lookup_var(self, name: str, resource_id: str) -> Any:
        # tfvars takes priority
        if name in self._var_values:
            return _clean_value(self._var_values[name])
        # fall back to variable default
        var_def = self._vars.get(name, {})
        if isinstance(var_def, dict) and "default" in var_def:
            return _clean_value(var_def["default"])
        # unresolvable
        self._flag_assumption(resource_id, f"var.{name}", None)
        return None

    def _flag_assumption(self, resource_id: str, ref: str, default: Any) -> None:
        msg = f"{resource_id}: '{ref}' could not be resolved"
        if default is not None:
            msg += f", assumed {default}"
        if msg not in self.assumptions:  # deduplicate
            self.assumptions.append(msg)
            console.print(f"[dim]  assumption: {msg}[/dim]")


def _clean_value(value: Any) -> Any:
    if isinstance(value, str):
        return _strip_quotes(value)
    if isinstance(value, list):
        return [_clean_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean_value(v) for k, v in value.items()}
    return value


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value
