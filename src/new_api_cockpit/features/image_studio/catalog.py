"""Resolve image capabilities only for the owner's live New API routes."""

from copy import deepcopy
import hashlib
import json
from . import contracts


def legacy(raw):
    """Read an old file once during migration, never on a paid request."""
    if len(raw) > 65536:
        raise contracts.ContractError("旧图片能力文件过大。")
    return contracts.validate_configuration(contracts.loads(raw))


def profile(settings):
    """User choices never specify a URL, a destination, a channel or a model mapping."""
    if not isinstance(settings, dict) or set(settings) - {
        "generation",
        "response",
        "edit",
        "sizes",
        "qualities",
        "formats",
    }:
        raise contracts.ContractError("图片配置字段无效。")
    generation = settings.get("generation", True)
    response = settings.get("response", "b64_json")
    edit = settings.get("edit", "none")
    if (
        type(generation) is not bool
        or response not in ("b64_json", "implicit")
        or edit not in ("none", "reference-only", "native-mask", "unavailable")
    ):
        raise contracts.ContractError("图片能力无效。")
    params = dict(
        allowed_fields=[],
        custom_size=False,
        backgrounds=[],
        input_fidelity=[],
        max_images=0,
    )
    for field, name in (
        ("size", "sizes"),
        ("quality", "qualities"),
        ("output_format", "formats"),
    ):
        params[name] = settings.get(name, [])
        if params[name]:
            params["allowed_fields"].append(field)
    op = dict(
        parameters=params,
        response={"format": "b64_json", "allowed_hosts": [], "allowed_networks": []},
    )
    if response == "b64_json":
        op["request_response_format"] = "b64_json"
    contracts._validate_operation(op, edit=False)
    editing = None
    if edit != "none":
        editing = deepcopy(op)
        editing["parameters"]["max_images"] = 4
        editing.update(
            local_strategy=edit, image_fields={"single": "image", "multiple": "image[]"}
        )
        contracts._validate_operation(editing, edit=True)
    return dict(
        revision="preferences-v1",
        evidence="New API endpoint / user settings",
        generation=op if generation else None,
        edit=editing,
    )


def route_revision(routes):
    # Includes all possible fallback paths. Do not send route data to the browser.
    material = [
        {
            key: r.get(key)
            for key in (
                "model",
                "channel_id",
                "type",
                "route_group",
                "priority",
                "weight",
                "model_mapping",
                "settings_revision",
                "base_url_revision",
                "pass_through_body_enabled",
                "global_pass_through_request_enabled",
                "no_param_override",
                "no_header_override",
                "no_affinity_override",
                "affinity_revision",
            )
        }
        for r in routes
    ]
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, default=str).encode()
    ).hexdigest()


def dynamic_config(model, routes, advertised, settings):
    """Only use an openai-adaptor contract when metadata or a manual rule exists.

    Existing protocol, safety, routing and input checks in contracts still apply.
    """
    data = deepcopy(contracts.EMPTY_CONFIG)
    if not routes or any(r["type"] != 1 for r in routes):
        return data
    options = {}
    for rule in settings:
        if rule.get("route") == route_revision(routes):
            options.update(rule["options"])
    if advertised:
        options["generation"] = True
    elif not options.get("generation") and options.get("edit", "none") == "none":
        return data
    data["profiles"]["effective"] = profile(options)
    data["models"][model] = {}
    for r in routes:
        global_mode = r.get("global_pass_through_request_enabled")
        local_mode = r.get("pass_through_body_enabled")
        if type(global_mode) is not bool or type(local_mode) is not bool:
            return contracts.EMPTY_CONFIG
        cid = str(r["channel_id"])
        data["channels"][cid] = dict(
            type=1,
            gateway="new-api-rc40-openai",
            mode="pass-through" if (local_mode or global_mode) else "rebuild",
            global_pass_through=global_mode,
            channel_pass_through=local_mode,
        )
        data["models"][model][cid] = dict(
            profile="effective",
            mapped_model=contracts._mapped_model(
                model, contracts._json_object(r.get("model_mapping"))
            ),
        )
    return contracts.validate_configuration(data)
