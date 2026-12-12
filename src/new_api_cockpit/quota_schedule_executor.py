"""Freeze targets, durably mark sending before HTTP, and never resend uncertain mutations."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import logging

from psycopg.types.json import Jsonb

from new_api_cockpit import balance, quota, currency_display
from new_api_cockpit import quota_schedule as schedules
from new_api_cockpit.report import TZ

# Manual quota adjustments and KEY group changes have their own limits.
WAVE_SIZE = 10


def _targets(groups, admin):
    if not groups or not set(groups).issubset(schedules.group_options()):
        raise ValueError("规则中的用户组已不存在，请更新规则；本次未修改额度。")
    with quota.connect() as conn:
        rows = conn.execute(
            """SELECT id,username,COALESCE(display_name,'') AS display_name,
            COALESCE("group",'') AS group_name,role FROM users
            WHERE deleted_at IS NULL AND status=1 AND COALESCE("group",'')=ANY(%s) ORDER BY id""",
            (groups,),
        ).fetchall()
    for row in rows:
        if admin["role"] != 100 and admin["role"] <= row["role"]:
            raise ValueError("组内存在执行管理员无权调整的用户；本次未修改额度。")
    return rows


def _check_wave(ids, groups, admin):
    with quota.connect() as conn:
        rows = conn.execute(
            """SELECT id,role FROM users WHERE id=ANY(%s)
            AND deleted_at IS NULL AND status=1 AND COALESCE("group",'')=ANY(%s)""",
            (ids, groups),
        ).fetchall()
    return {
        row["id"] for row in rows if admin["role"] == 100 or admin["role"] > row["role"]
    }


def _attempt(admin, item):
    try:
        quota._call_manage(
            admin, item["user_id"], item["operation"], item["amount_units"]
        )
    except quota.QuotaRequestUncertain:
        return {
            "user_id": item["user_id"],
            "status": "unknown",
            "message": "请求结果不明确，请核对 New API 额度及审计日志；未自动重试。",
        }
    except quota.QuotaError:
        return {
            "user_id": item["user_id"],
            "status": "failed",
            "message": "New API 拒绝了额度调整，请核对用户权限及服务日志。",
        }
    except Exception:
        # Network/process failures can occur after upstream commit. Do not leak credentials.
        return {
            "user_id": item["user_id"],
            "status": "unknown",
            "message": "请求异常，结果需人工核对；未自动重试。",
        }
    return {"user_id": item["user_id"], "status": "success", "message": ""}


def _abort(run_id, message):
    with balance.connect() as conn:
        run = conn.execute(
            "SELECT status FROM quota_schedule_runs WHERE id=%s FOR UPDATE", (run_id,)
        ).fetchone()
        if not run or run["status"] != "running":
            return
        schedules.finish_run(conn, run_id, message)


def execute(run_id, leader_check):
    """Only called by the lock-holding worker; it must stop if its lock connection dies."""
    leader_check()
    with balance.connect() as conn:
        run = conn.execute(
            """SELECT x.*,r.enabled,r.deleted_at FROM quota_schedule_runs x
            JOIN quota_schedule_rules r ON r.id=x.rule_id WHERE x.id=%s FOR UPDATE OF x,r""",
            (run_id,),
        ).fetchone()
        if not run or run["status"] != "queued":
            return
        # The timer claims several rules at once. Time spent queued or waiting
        # for the row locks counts towards the start window, execution does not.
        started_at = datetime.now(TZ)
        if (
            not run["enabled"]
            or run["deleted_at"] is not None
            or started_at - run["scheduled_for"] > schedules.START_WINDOW
        ):
            schedules.finish_run(conn, run_id)
            return
        conn.execute(
            "UPDATE quota_schedule_runs SET status='running',started_at=%s WHERE id=%s",
            (started_at, run_id),
        )
        frozen = run["snapshot"]
    try:
        if frozen.get("currency"):
            # Price this occurrence once, not once per wave or per recipient.
            frozen.update(schedules.rule_adjustment(frozen).snapshot())
        else:
            with quota.connect() as source:
                frozen["quote"] = currency_display.audit_quote(source)
        # Preflight needs the role only. Obtain the executor's credential once
        # per wave, including the first one, immediately before dispatch.
        admin = schedules.actor(user_id=frozen["executor_user_id"], require_pat=False)
        original_role = admin["role"]
        targets = _targets(frozen["groups"], admin)
    except ValueError as exc:
        logging.getLogger(__name__).warning("定时调额任务 %s 未发起：%s", run_id, exc)
        _abort(run_id, str(exc))
        return
    leader_check()
    with balance.connect() as conn:
        status = conn.execute(
            "SELECT status FROM quota_schedule_runs WHERE id=%s FOR UPDATE", (run_id,)
        ).fetchone()
        if not status or status["status"] != "running":
            return
        if targets:
            frozen.update(planned_count=len(targets), skipped_count=0)
            conn.execute(
                "UPDATE quota_schedule_runs SET snapshot=%s WHERE id=%s",
                (Jsonb(frozen), run_id),
            )
            conn.cursor().executemany(
                """INSERT INTO quota_schedule_run_targets
                (run_id,user_id,username,display_name,group_name,operation,amount_units)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                [
                    (
                        run_id,
                        target["id"],
                        target["username"],
                        target["display_name"],
                        target["group_name"],
                        frozen["operation"],
                        frozen["amount_units"],
                    )
                    for target in targets
                ],
            )
    # Snapshot rows and sending states are COMMITTED before any external request.
    with ThreadPoolExecutor(max_workers=WAVE_SIZE) as pool:
        while True:
            leader_check()
            with balance.connect() as conn:
                current = conn.execute(
                    "SELECT status FROM quota_schedule_runs WHERE id=%s FOR UPDATE",
                    (run_id,),
                ).fetchone()
                if not current or current["status"] != "running":
                    return
                wave = conn.execute(
                    """SELECT * FROM quota_schedule_run_targets WHERE run_id=%s
                    ORDER BY user_id LIMIT %s""",
                    (run_id, WAVE_SIZE),
                ).fetchall()
                if not wave:
                    schedules.finish_run(conn, run_id)
                    return
            try:
                admin = schedules.actor(user_id=frozen["executor_user_id"])
                if admin["role"] < original_role:
                    raise quota.QuotaError("执行管理员权限已降低。")
                eligible = _check_wave(
                    [item["user_id"] for item in wave], frozen["groups"], admin
                )
            except ValueError:
                _abort(run_id, "执行管理员身份或权限校验失败，已停止后续批次。")
                return
            sending = [item for item in wave if item["user_id"] in eligible]
            skipped = len(wave) - len(sending)
            leader_check()
            with balance.connect() as conn:
                current = conn.execute(
                    "SELECT status FROM quota_schedule_runs WHERE id=%s FOR UPDATE",
                    (run_id,),
                ).fetchone()
                if not current or current["status"] != "running":
                    return
                if skipped:
                    # Commit the skipped count and remove those targets together.
                    # They must never acquire a request journal entry on restart.
                    frozen["skipped_count"] += skipped
                    conn.execute(
                        "UPDATE quota_schedule_runs SET snapshot=%s WHERE id=%s",
                        (Jsonb(frozen), run_id),
                    )
                if sending:
                    conn.execute(
                        """INSERT INTO quota_schedule_run_items
                    (run_id,user_id,username,display_name,group_name,operation,amount_units,status,request_started_at)
                    SELECT run_id,user_id,username,display_name,group_name,operation,amount_units,'sending',now()
                    FROM quota_schedule_run_targets WHERE run_id=%s AND user_id=ANY(%s)""",
                        (run_id, [item["user_id"] for item in sending]),
                    )
                conn.execute(
                    "DELETE FROM quota_schedule_run_targets WHERE run_id=%s AND user_id=ANY(%s)",
                    (
                        run_id,
                        [item["user_id"] for item in wave],
                    ),
                )
            if not sending:
                continue
            results = list(pool.map(lambda item: _attempt(admin, item), sending))
            with balance.connect() as conn:
                current = conn.execute(
                    "SELECT status FROM quota_schedule_runs WHERE id=%s FOR UPDATE",
                    (run_id,),
                ).fetchone()
                if not current or current["status"] != "running":
                    return  # Another leader recovered this run. Never overwrite its unknown records.
                with conn.cursor() as cur:
                    cur.executemany(
                        """UPDATE quota_schedule_run_items SET status=%s,message=%s,finished_at=now()
                        WHERE run_id=%s AND user_id=%s AND status='sending'""",
                        [
                            (r["status"], r["message"], run_id, r["user_id"])
                            for r in results
                        ],
                    )
                if any(result["status"] != "success" for result in results):
                    schedules.finish_run(
                        conn,
                        run_id,
                        "部分请求结果不明确，已停止后续批次。"
                        if any(result["status"] == "unknown" for result in results)
                        else "额度调整请求失败，已停止后续批次。",
                    )
                    return
