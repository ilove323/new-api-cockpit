"""Filter semantics shared by the usage table and its RMB workbook."""

from dataclasses import dataclass
from werkzeug.datastructures import MultiDict

REPEATED = {"user_id", "unowned_user", "model", "token_id", "group"}


def selection_args(request, *, export=False):
    """Large selections use JSON arrays; never take the ledger or period from JSON."""
    args = request.args
    if any(len(args.getlist(field)) > 1 for field in ("scope_id", "start", "end")):
        raise ValueError("账本和查询时间不能重复。")
    if request.method == "GET":
        return args
    allowed = REPEATED if export else {"token_id", "group"}
    if (request.content_length or 0) > 2 * 1024 * 1024:
        raise ValueError("筛选项过多。")
    body = request.get_json(silent=True)
    if (
        not isinstance(body, dict)
        or not body
        or set(body) - allowed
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


@dataclass(frozen=True)
class ExportSelection:
    query: dict
    users: set
    unowned: set
    models: set
    summarize_models: bool

    @classmethod
    def parse(cls, args):
        if (
            args.get("model_mode", "model") not in {"summary", "model"}
            or len(args.getlist("model_mode")) > 1
            or "user" in args
        ):
            raise ValueError("筛选导出请使用 user_id 和有效的模型展示方式。")
        unowned = _values(args, "unowned_user", 256)
        if _flag(args, "missing_user"):
            unowned.add(None)
        models = _values(args, "model", 512)
        if _flag(args, "missing_model"):
            models.add(None)
        return cls(
            detail_filters(args),
            set(_ids(args, "user_id")),
            unowned,
            models,
            args.get("model_mode") == "summary",
        )

    def matches(self, row):
        if self.models and row["model_name"] not in self.models:
            return False
        if not self.users and not self.unowned:
            return True
        if row["user_id"] is None:
            return row["username"] in self.unowned
        return row["user_id"] in self.users
