"""Reads and merges Terraform .tf, .tfvars and .tfstate files."""

import json
from pathlib import Path
from typing import Any

import hcl2
from rich.console import Console

console = Console(stderr=True)


def read_tf_directory(path: Path) -> dict[str, Any]:
    """
    Parse all .tf and .tfvars files under path.
    Returns merged dict with keys: resources, variables, locals, outputs, var_values.
    """
    result: dict[str, Any] = {
        "resources": {},
        "variables": {},
        "root_variables": {},
        "variables_by_dir": {},
        "locals": {},
        "outputs": {},
        "var_values": {},  # from .tfvars
        "var_values_by_dir": {},
        "modules": {},
        "providers": {},
        "state_resources": {},
    }

    tf_files = sorted(path.rglob("*.tf"))
    tfvars_files = sorted(path.rglob("*.tfvars"))
    tfstate_files = sorted(path.rglob("*.tfstate"))

    # Skip .terraform cache dir
    tf_files = [f for f in tf_files if ".terraform" not in f.parts]
    tfvars_files = [f for f in tfvars_files if ".terraform" not in f.parts]
    tfstate_files = [f for f in tfstate_files if ".terraform" not in f.parts]

    for tf_file in tf_files:
        _merge_tf_file(tf_file, result, path)

    _merge_module_source_files(result, path)

    for var_file in tfvars_files:
        _merge_tfvars_file(var_file, result)

    _attach_module_context(result, path)

    for state_file in tfstate_files:
        _merge_tfstate_file(state_file, result)

    return result


def _merge_tf_file(path: Path, result: dict[str, Any], root: Path) -> None:
    try:
        with path.open(encoding="utf-8-sig") as f:
            parsed = hcl2.load(f)
    except Exception as e:
        console.print(f"[yellow]⚠ Could not parse {path.name}: {e}[/yellow]")
        return

    for block_type, blocks in parsed.items():
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if block_type == "resource":
                for rtype, instances in block.items():
                    rtype = rtype.strip('"')
                    for rname, attrs in instances.items():
                        rname = rname.strip('"')
                        key = f"{rtype}.{rname}"
                        result["resources"][key] = {
                            "type": rtype,
                            "name": rname,
                            "attrs": attrs if isinstance(attrs, dict) else {},
                            "path": path,
                        }
            elif block_type == "variable":
                for vname, vattrs in block.items():
                    vname = vname.strip('"')
                    result["variables"][vname] = vattrs
                    dir_key = str(path.parent.resolve())
                    result["variables_by_dir"].setdefault(dir_key, {})[vname] = vattrs
                    if path.parent.resolve() == root.resolve():
                        result["root_variables"][vname] = vattrs
            elif block_type == "locals":
                result["locals"].update(block)
            elif block_type == "output":
                for oname, oattrs in block.items():
                    result["outputs"][oname] = oattrs
            elif block_type == "module":
                for mname, mattrs in block.items():
                    mname = mname.strip('"')
                    result["modules"][mname] = {
                        "attrs": mattrs if isinstance(mattrs, dict) else {},
                        "path": path,
                        "caller_dir": path.parent.resolve(),
                    }
            elif block_type == "provider":
                for pname, pattrs in block.items():
                    pname = pname.strip('"')
                    if not isinstance(pattrs, dict):
                        result["providers"][pname] = pattrs
                        continue

                    alias = pattrs.get("alias")
                    if isinstance(alias, str):
                        alias = alias.strip('"').strip("'")
                    key = f"{pname}.{alias}" if alias else pname
                    result["providers"][key] = pattrs


def _merge_tfvars_file(path: Path, result: dict[str, Any]) -> None:
    try:
        with path.open(encoding="utf-8-sig") as f:
            parsed = hcl2.load(f)
        result["var_values"].update(parsed)
        dir_key = str(path.parent.resolve())
        result["var_values_by_dir"].setdefault(dir_key, {}).update(parsed)
    except Exception as e:
        console.print(f"[yellow]⚠ Could not parse {path.name}: {e}[/yellow]")


def _attach_module_context(result: dict[str, Any], root: Path) -> None:
    """Map resources under local module sources to the module input values."""
    root = root.resolve()
    result["module_var_values"] = {}
    result["module_variables"] = {}
    for module_name, module in result.get("modules", {}).items():
        attrs = dict(module.get("attrs", {}))
        source = attrs.pop("source", None)
        if not isinstance(source, str):
            continue

        source_path = (module["path"].parent / source.strip('"')).resolve()
        result["module_var_values"][module_name] = {
            k: v for k, v in attrs.items()
            if not k.startswith("__")
        }

        for block in result["resources"].values():
            resource_path = block.get("path")
            if not isinstance(resource_path, Path):
                continue
            try:
                resource_path.resolve().relative_to(source_path)
            except ValueError:
                continue
            block["module"] = module_name

        result["module_variables"][module_name] = {}
        for tf_file in source_path.rglob("*.tf"):
            try:
                with tf_file.open(encoding="utf-8-sig") as f:
                    parsed = hcl2.load(f)
            except Exception:
                continue
            for block in parsed.get("variable", []):
                for vname, vattrs in block.items():
                    vname = vname.strip('"')
                    result["module_variables"][module_name][vname] = vattrs


def _merge_module_source_files(result: dict[str, Any], root: Path) -> None:
    seen = {
        block.get("path").resolve()
        for block in result.get("resources", {}).values()
        if isinstance(block.get("path"), Path)
    }
    for module in list(result.get("modules", {}).values()):
        attrs = module.get("attrs", {})
        source = attrs.get("source") if isinstance(attrs, dict) else None
        if not isinstance(source, str) or "://" in source:
            continue
        source_path = (module["path"].parent / source.strip('"')).resolve()
        if not source_path.exists():
            continue
        for tf_file in source_path.rglob("*.tf"):
            tf_file = tf_file.resolve()
            if tf_file in seen or ".terraform" in tf_file.parts:
                continue
            _merge_tf_file(tf_file, result, root)
            seen.add(tf_file)


def _merge_tfstate_file(path: Path, result: dict[str, Any]) -> None:
    try:
        state = json.loads(path.read_text())
    except Exception as e:
        console.print(f"[yellow]⚠ Could not parse {path.name}: {e}[/yellow]")
        return

    for item in state.get("resources", []):
        if item.get("mode") != "managed":
            continue
        rtype = item.get("type")
        rname = item.get("name")
        for index, instance in enumerate(item.get("instances", []) or []):
            attrs = instance.get("attributes", {})
            suffix = f"[{index}]" if len(item.get("instances", [])) > 1 else ""
            key = f"{rtype}.{rname}{suffix}"
            result["state_resources"][key] = {
                "type": rtype,
                "name": rname,
                "attrs": attrs if isinstance(attrs, dict) else {},
            }
