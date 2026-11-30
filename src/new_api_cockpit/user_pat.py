"""One per-user PAT resolver, with encrypted, recoverable database issuance."""

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import string
import sys
import warnings
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import auth, balance
from .locks import USER_PAT_NAMESPACE

SOURCE = "COCKPIT_PAT_SOURCE_INSTANCE_ID"
ENCRYPTION_KEY = "COCKPIT_PAT_ENCRYPTION_KEY"
PAT_FORMAT = re.compile(r"nap_[A-Za-z0-9]{43}")
# Historical serialization tag, not a role or a selection key. Keep writing it
# so registrations remain readable after a Cockpit-only rollback.
_CIPHERTEXT_VERSION = "admin-management"
PERSONAL_SCOPES = frozenset(
    {
        "account_security:read",
        "account_security:write",
        "api_key:read",
        "api_key:reveal",
        "api_key:write",
        "profile:read",
        "profile:write",
        "usage:read",
        "wallet:read",
        "wallet:write",
    }
)
# The same managed credential covers the selected user's Cockpit capabilities.
# These are the only additional scopes Cockpit needs from an administrator;
# deriving them from the live owner role is not a second credential provider.
MANAGED_ADMIN_SCOPES = PERSONAL_SCOPES | {"user:read", "user:write"}


def _issuance_scopes(subject):
    return MANAGED_ADMIN_SCOPES if subject["role"] >= 10 else PERSONAL_SCOPES


class CredentialError(ValueError):
    """Safe to display; never includes a credential or a connection string."""


class _CredentialParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse includes invalid argument text in its default diagnostics.
        # An accidentally pasted PAT must not be echoed in the error message.
        super().error("用法为 bind/unbind <管理员ID>；PAT 只能在提示符输入。")


@dataclass(frozen=True, slots=True)
class RequestCredential:
    value: str = field(repr=False)
    identity: auth.VerifiedPat


def for_request(identity, value):
    if (
        isinstance(identity, auth.VerifiedPat)
        and value
        and (value.startswith("nap_") or configured())
    ):
        return RequestCredential(value, identity)
    return None


def configured():
    # A partial configuration must fail closed, not use a legacy credential.
    return bool(os.environ.get(SOURCE) or os.environ.get(ENCRYPTION_KEY))


def _settings():
    try:
        source = str(UUID(os.environ[SOURCE]))
        cipher = Fernet(os.environ[ENCRYPTION_KEY].encode("ascii"))
    except (KeyError, ValueError, UnicodeError):
        raise CredentialError("请配置有效的 Cockpit PAT 实例 ID 和加密密钥。") from None
    return source, cipher


def _check_identity(identity, user_id, scopes, role):
    if identity["id"] != user_id or (role is not None and identity["role"] != role):
        raise CredentialError("PAT 不属于本次执行用户，或用户权限已变更。")
    if identity.scopes is None or not set(scopes) <= identity.scopes:
        raise CredentialError("PAT 缺少当前操作所需的权限。")


def _verify(value, user_id, scopes=(), *, role=None, allow_user=False):
    if not isinstance(value, str) or not PAT_FORMAT.fullmatch(value):
        raise CredentialError("请使用通过 New API 官方签发的新版 PAT。")
    try:
        identity = (
            auth.verify_pat(value, allow_user=True)
            if allow_user
            else auth.verify_pat(value)
        )
    except (auth.LoginRequired, auth.LoginForbidden):
        raise CredentialError("PAT 已过期、撤销或账号不可用。") from None
    except auth.AuthUnavailable:
        raise CredentialError("暂时无法验证 PAT，未发起业务操作。") from None
    _check_identity(identity, user_id, scopes, role)


def bind(user_id, value):
    """Explicit enrollment from a trusted deployment CLI; never issue a PAT."""
    source, cipher = _settings()
    _verify(value, user_id)
    ciphertext = cipher.encrypt(
        json.dumps([source, user_id, _CIPHERTEXT_VERSION, value]).encode("utf-8")
    ).decode("ascii")
    try:
        with balance.connect() as conn:
            _lock_user_pat(conn, source, user_id)
            conn.execute(
                """INSERT INTO cockpit_admin_pats (source_instance_id,user_id,ciphertext)
                   VALUES (%s,%s,%s) ON CONFLICT (source_instance_id,user_id)
                   DO UPDATE SET ciphertext=EXCLUDED.ciphertext, updated_at=now(),
                     credential_origin='registered', generation_id=NULL,
                     token_hash=NULL, token_hint=NULL, upstream_token_id=NULL,
                     scopes='[]', expires_at=0, state='active', audit_recorded=false,
                     created_by=NULL, created_by_name=NULL""",
                (source, user_id, ciphertext),
            )
    except (psycopg.Error, ValueError):
        raise CredentialError("无法保存管理员 PAT，请检查监控库和启动迁移。") from None


def unbind(user_id):
    source, _ = _settings()
    try:
        with balance.connect() as conn:
            _lock_user_pat(conn, source, user_id)
            conn.execute(
                "DELETE FROM cockpit_admin_pats WHERE source_instance_id=%s AND user_id=%s",
                (source, user_id),
            )
    except (psycopg.Error, ValueError):
        raise CredentialError("无法移除管理员 PAT，请检查监控库和启动迁移。") from None


def _source_connection(*, write=False):
    return psycopg.connect(
        connect_timeout=8,
        row_factory=dict_row,
        options=(
            "-c default_transaction_read_only="
            + ("off" if write else "on")
            + " -c statement_timeout=10000 -c lock_timeout=5000"
        ),
    )


def _lock_user_pat(conn, source, user_id):
    lock_key = int.from_bytes(
        hashlib.sha256(f"{source}:{user_id}".encode()).digest()[:4],
        "big",
        signed=True,
    )
    conn.execute("SELECT pg_advisory_lock(%s,%s)", (USER_PAT_NAMESPACE, lock_key))


def _authorize_actor(subject, actor_id):
    """Recheck the trusted administrator and owner; never trust a supplied role."""
    try:
        with _source_connection() as conn:
            rows = conn.execute(
                "SELECT id,username,role,status FROM users "
                "WHERE id=ANY(%s) AND deleted_at IS NULL",
                ([actor_id, subject["id"]],),
            ).fetchall()
    except psycopg.Error:
        raise CredentialError("暂时无法核对 PAT 操作者与所属用户。") from None
    users = {row["id"]: row for row in rows}
    operator, owner = users.get(actor_id), users.get(subject["id"])
    if (
        not operator
        or operator["status"] != 1
        or operator["role"] < 10
        or not owner
        or owner["status"] != 1
        or owner["role"] != subject["role"]
        or (
            actor_id != owner["id"]
            and operator["role"] != 100
            and operator["role"] <= owner["role"]
        )
    ):
        raise CredentialError("无权为本次执行用户取用或补建 PAT，或账号状态已变更。")
    return operator


def _decode_stored(row, source, user_id, cipher):
    try:
        payload = json.loads(cipher.decrypt(row["ciphertext"].encode("ascii")))
        if row["credential_origin"] == "registered":
            owner_source, owner_id, version, value = payload
            if (owner_source, owner_id, version) != (
                source,
                user_id,
                _CIPHERTEXT_VERSION,
            ):
                raise ValueError()
        else:
            if (
                payload["source"] != source
                or payload["user_id"] != user_id
                or payload["generation"] != str(row["generation_id"])
                or payload["token_hash"] != row["token_hash"]
                or payload["actor_id"] != row["created_by"]
                or payload["actor_name"] != row["created_by_name"]
            ):
                raise ValueError()
            value = payload["token"]
            if (
                hashlib.sha256(value.encode()).hexdigest() != row["token_hash"]
                or value[-4:] != row["token_hint"]
                or row["expires_at"] != 0
                or frozenset(row["scopes"])
                not in {PERSONAL_SCOPES, MANAGED_ADMIN_SCOPES}
            ):
                raise ValueError()
        if not isinstance(value, str) or not PAT_FORMAT.fullmatch(value):
            raise ValueError()
    except (InvalidToken, ValueError, KeyError, TypeError, AttributeError):
        raise CredentialError(
            "PAT 无法解密或身份不匹配，请检查凭据和加密密钥。"
        ) from None
    return value


def _ensure_source_pat(actor_id, user_id, source, row):
    try:
        with _source_connection(write=True) as conn:
            result = conn.execute(
                "SELECT * FROM public.statistics_ensure_user_pat_v2(%s,%s,%s,%s,%s,%s)",
                (
                    actor_id,
                    user_id,
                    UUID(source),
                    row["generation_id"],
                    row["token_hash"],
                    row["token_hint"],
                ),
            ).fetchone()
            if result and result["issuance_state"] in {"created", "existing"}:
                # Read after the function (not in an outer-query join/snapshot):
                # it may have upgraded this same token's intact legacy profile.
                grant = conn.execute(
                    "SELECT scopes FROM public.user_access_tokens "
                    "WHERE token_hash=%s AND user_id=%s",
                    (row["token_hash"], user_id),
                ).fetchone()
                try:
                    result["scopes"] = frozenset(json.loads(grant["scopes"]))
                except (TypeError, ValueError, KeyError):
                    raise CredentialError(
                        "PAT 签发权限无法确认，未发起业务操作。"
                    ) from None
    except (psycopg.errors.UndefinedFunction, psycopg.errors.InsufficientPrivilege):
        raise CredentialError(
            "新版 PAT 补建函数尚未安装或授权，请按部署文档配置。"
        ) from None
    except psycopg.errors.RaiseException as exc:
        messages = {
            "PAT limit reached": "所属用户已达到 20 个 PAT 上限，请先在 New API 清理不再使用的凭据。",
            "invalid operator": "PAT 操作者已停用、删除或不具备管理员权限。",
            "unavailable target": "PAT 所属用户不存在、已删除或已停用。",
            "insufficient permission": "无权为同级或更高权限用户取用或补建 PAT。",
            "scoped PAT schema unavailable": "New API 尚未创建新版 PAT 表，请先完成上游升级。",
        }
        raise CredentialError(
            messages.get(
                exc.diag.message_primary, "源库拒绝 PAT 签发，未发起业务操作。"
            )
        ) from None
    except psycopg.Error:
        # The source commit may have succeeded. Keep the durable pending secret
        # and retry ONLY this generation's receipt, never the business request.
        raise CredentialError(
            "PAT 补建暂不可确认，已保留凭据供同代次核对，未发起业务操作。"
        ) from None
    if not result or result["issuance_state"] not in {
        "created",
        "existing",
        "revoked",
        "changed",
    }:
        raise CredentialError("PAT 签发回执无效，未发起业务操作。")
    return result


def _resolve_stored(subject, scopes, actor_id, source, cipher):
    user_id = subject["id"]
    try:
        # balance.connect() is a dedicated, closing connection, not a pool. Its
        # session lock survives the pending commit and is released on close.
        with balance.connect() as conn:
            _lock_user_pat(conn, source, user_id)
            row = conn.execute(
                "SELECT * FROM cockpit_admin_pats WHERE source_instance_id=%s AND user_id=%s",
                (source, user_id),
            ).fetchone()
            if not row:
                operator = _authorize_actor(subject, actor_id)
                issued_scopes = _issuance_scopes(subject)
                if not set(scopes) <= issued_scopes:
                    raise CredentialError(
                        "本次执行用户无权获得当前操作所需的 PAT 权限。"
                    )
                balance.require_schema()
                generation = uuid4()
                value = "nap_" + "".join(
                    secrets.choice(string.ascii_letters + string.digits)
                    for _ in range(43)
                )
                fingerprint = hashlib.sha256(value.encode()).hexdigest()
                ciphertext = cipher.encrypt(
                    json.dumps(
                        {
                            "source": source,
                            "user_id": user_id,
                            "generation": str(generation),
                            "token_hash": fingerprint,
                            "token": value,
                            "actor_id": operator["id"],
                            "actor_name": operator["username"],
                        }
                    ).encode()
                ).decode("ascii")
                row = conn.execute(
                    """INSERT INTO cockpit_admin_pats
                       (source_instance_id,user_id,ciphertext,credential_origin,
                        generation_id,token_hash,token_hint,scopes,expires_at,state,
                        created_by,created_by_name)
                       VALUES (%s,%s,%s,'issued',%s,%s,%s,%s,0,'pending',%s,%s) RETURNING *""",
                    (
                        source,
                        user_id,
                        ciphertext,
                        generation,
                        fingerprint,
                        value[-4:],
                        Jsonb(sorted(issued_scopes)),
                        operator["id"],
                        operator["username"],
                    ),
                ).fetchone()
                # Do not issue upstream before the unique plaintext is durable.
                conn.commit()
            if row["state"] == "blocked":
                raise CredentialError(
                    "该用户托管 PAT 已撤销或授权已变更，不会自动补建。"
                )
            value = _decode_stored(row, source, user_id, cipher)
            if row["credential_origin"] == "issued":
                result = _ensure_source_pat(actor_id, user_id, source, row)
                if result["issuance_state"] in {"revoked", "changed"}:
                    conn.execute(
                        "UPDATE cockpit_admin_pats SET state='blocked',updated_at=now() "
                        "WHERE source_instance_id=%s AND user_id=%s",
                        (source, user_id),
                    )
                    conn.commit()
                    raise CredentialError(
                        "该用户托管 PAT 已撤销或授权已变更，不会自动补建。"
                    )
                if result["scopes"] != _issuance_scopes(subject):
                    raise CredentialError(
                        "PAT 补建权限与执行用户不符，请检查新版源库函数。"
                    )
                if not row["audit_recorded"]:
                    # Reuse the existing management journal, with a stable ID
                    # so a crash between journal and state commits cannot dupe it.
                    from . import user_management

                    user_management._record_pat_creation(
                        {"id": row["created_by"], "username": row["created_by_name"]},
                        subject,
                        operation_id=row["generation_id"],
                    )
                activated = conn.execute(
                    """UPDATE cockpit_admin_pats SET state='active',upstream_token_id=%s,
                       scopes=%s,audit_recorded=true,updated_at=now()
                       WHERE source_instance_id=%s AND user_id=%s
                       AND credential_origin='issued' AND generation_id=%s
                       RETURNING user_id""",
                    (
                        result["upstream_token_id"],
                        Jsonb(sorted(result["scopes"])),
                        source,
                        user_id,
                        row["generation_id"],
                    ),
                ).fetchone()
                if not activated:
                    raise CredentialError("PAT 保存状态已变化，未发起业务操作。")
                conn.commit()
            _verify(value, user_id, scopes, role=subject["role"], allow_user=True)
            return value
    except psycopg.Error:
        raise CredentialError(
            "无法保存或读取用户 PAT，请检查监控库和启动迁移。"
        ) from None


def get_user_pat(subject, scopes, *, actor_id, supplied=None):
    """Resolve the selected user's PAT, including authorized cross-user use."""
    user_id, role = subject["id"], subject["role"]
    if supplied is not None:
        # Constructed only after request_identity() validated the bearer.
        # Never substitute a more privileged stored token for a scoped request.
        if actor_id != user_id or not PAT_FORMAT.fullmatch(supplied.value):
            raise CredentialError("请使用通过 New API 官方签发的新版 PAT。")
        _check_identity(supplied.identity, user_id, scopes, role)
        return supplied.value
    if actor_id != user_id:
        _authorize_actor(subject, actor_id)
    source, cipher = _settings()
    return _resolve_stored(subject, scopes, actor_id, source, cipher)


def main():
    parser = _CredentialParser(description="登记/移除官方签发的管理员 PAT")
    parser.add_argument("action", choices=("bind", "unbind"))
    parser.add_argument("user_id", type=int)
    args = parser.parse_args()
    if args.user_id <= 0:
        parser.error("user_id 必须是管理员的正整数 ID")
    try:
        if args.action == "bind":
            if not sys.stdin.isatty():
                raise CredentialError(
                    "请在交互式终端中输入 PAT；不接受命令参数或管道。"
                )
            # Refuse getpass's echo-enabled fallback rather than exposing input.
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                value = getpass.getpass("New API 管理员 PAT: ")
            bind(args.user_id, value)
        else:
            unbind(args.user_id)
    except getpass.GetPassWarning:
        parser.exit(1, "此终端不能隐藏输入，未登记 PAT。\n")
    except CredentialError as exc:
        parser.exit(1, f"{exc}\n")
    print("管理员 PAT 已登记。" if args.action == "bind" else "本地 PAT 登记已移除。")


if __name__ == "__main__":
    main()
