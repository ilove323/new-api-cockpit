"""Filter semantics shared by the usage table and its RMB workbook."""

from dataclasses import dataclass
from werkzeug.datastructures import MultiDict

REPEATED = {"user_id", "unowned_user", "model", "token_id", "group"}


def selection_args(request):
    """Large selections use JSON arrays; never take the ledger or period from JSON."""
    args = request.args
    if any(len(args.getlist(field)) > 1 for field in ("scope_id", "start", "end")):
        raise ValueError("账本和查询时间不能重复。")
    if request.method == "GET":
        return args
    if (request.content_length or 0) > 2 * 1024 * 1024:
        raise ValueError("筛选项过多。")
    body = request.get_json(silent=True)
    if (
        not isinstance(body, dict)
        or not body
        or set(body) - REPEATED
        or set(args) & REPEATED
    ):
        raise ValueError("请将多选项放入 JSON 对象，查询范围放在网址中。")
    values = MultiDict(args)
    for name, items in body.items():
        if (
            not isinstance(items, list)
            or not items
            or not all(isinstance(v, str) for v in items)
        ):
            raise ValueError("多选项必须为非空字符串数组。")
        values.setlist(name, items)
    return values


def _values(args, name, width):
    values = args.getlist(name)
    if len(values) > 500 or any(len(v) > width or "\x00" in v for v in values):
        raise ValueError(f"筛选参数 {name} 无效或超过 500 项。")
    return set(values)


def _ids(args, name):
    values = _values(args, name, 19)
    if any(
        not raw.isascii() or not raw.isdecimal() or int(raw) > 9223372036854775807
        for raw in values
    ):
        raise ValueError(f"请选择有效的 {name}。")
    return sorted({int(raw) for raw in values})


def _flag(args, name):
    if len(args.getlist(name)) > 1 or args.get(name, "0") not in {"0", "1"}:
        raise ValueError(f"筛选参数 {name} 无效。")
    return args.get(name) == "1"


def detail_filters(args):
    ids = _ids(args, "token_id")
    if _flag(args, "missing_token"):
        ids.append(None)
    return dict(
        by_token=_flag(args, "by_token"),
        token_ids=ids or None,
        groups=sorted(_values(args, "group", 128)) or None,
    )


def dimensions(args):
    """Explicit API filters. An empty list of choices means no detail filter."""
    owners = _ids(args, "user_id")
    user = args.get("user", "").strip()
    if len(args.getlist("user")) > 1 or len(user) > 256 or "\x00" in user:
        raise ValueError("用户名筛选无效。")
    unowned = sorted(_values(args, "unowned_user", 256))
    if _flag(args, "missing_user"):
        unowned.append(None)
    if user and (owners or unowned):
        raise ValueError("请按用户名或用户 ID 选择一种方式筛选。")
    models = sorted(_values(args, "model", 512))
    if _flag(args, "missing_model"):
        models.append(None)
    if not (owners or unowned or user or models):
        return {}
    return {"dimensions": Dimensions(owners, unowned, models, user)}


@dataclass(frozen=True)
class Dimensions:
    owners: list[int]
    unowned: list[str | None]
    models: list[str | None]
    username: str

    def bind(self, params):
        """Return only static predicates. All user values stay in driver parameters."""
        clauses = []
        if self.username:
            params["match_username"] = self.username
            clauses.append("username=%(match_username)s")
        identity = []
        if self.owners:
            params["match_owners"] = self.owners
            identity.append("user_id=ANY(%(match_owners)s::bigint[])")
        if self.unowned:
            params["match_unowned"] = self.unowned
            name = "username=ANY(%(match_unowned)s::text[])"
            if None in self.unowned:
                name += " OR username IS NULL"
            identity.append(f"(user_id IS NULL AND ({name}))")
        if identity:
            clauses.append("(" + " OR ".join(identity) + ")")
        if self.models:
            params["match_models"] = self.models
            expr = "model_name=ANY(%(match_models)s::text[])"
            if None in self.models:
                expr += " OR model_name IS NULL"
            clauses.append("(" + expr + ")")
        return "".join(" AND " + clause for clause in clauses)


@dataclass(frozen=True)
class ExportSelection:
    query: dict
    summarize_models: bool

    @classmethod
    def parse(cls, args):
        if (
            args.get("model_mode", "model") not in {"summary", "model"}
            or len(args.getlist("model_mode")) > 1
            or "user" in args
        ):
            raise ValueError("筛选导出请使用 user_id 和有效的模型展示方式。")
        return cls(
            {**detail_filters(args), **dimensions(args)},
            args.get("model_mode") == "summary",
        )
