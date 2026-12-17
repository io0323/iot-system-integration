"""S4b 作品03（gw-01）の再起動：SIGKILL（異常終了）と SIGTERM（正常終了）のあと、すぐ起動し直す。

gw-01 の状態ディレクトリ（履歴DB・正常停止の印・前回の OS の boot_id）は消さない（P2 決定事項3）。
new_os_boot（OS の再起動）はコンテナでは作れないので作品03 の単体テストに任せる（docs/test-spec.md）。

SIGKILL：
  - Mosquitto が gw-01 の LWT（offline の state）を出す（第2章 state「LWTでoffline」）。mcu-c-01 の最後の state は
    bridged_by gw-01 なので、受信側はそれを状態不明として扱う（第5章 v0.2.1）。gw-01 が止まっている間、
    mcu-c-01 名義の電文は出ない
  - 起動し直した gw-01 は online の state → BOOT（1回）。reset_reason は watchdog（第6章 v0.2.5：ソフトウェアの
    異常による再起動は watchdog。作品03 詳細設計：正常停止の印なし・OS の boot_id が前回と同じ → watchdog、
    platform_reason same_os_boot）
SIGTERM：
  - gw-01 が自分で offline の state を出して終わる。起動し直すと BOOT の reset_reason は software
    （作品03 詳細設計：正常停止の印あり → software、platform_reason clean_shutdown_marker）
mcu-c-01 の online への戻り（v0.2.6 #56）：
  - 起動直後は新しい STATE を受けるまで TELEMETRY・EVENT・ACK を変換せずに捨てる（第7章「STATE待ち」）。作品01 から
    最初のフレームを受けたら GET_STATUS で STATE を求める。上限は HEARTBEAT の周期（1秒）＋最長8秒。時間を記録する
  - 作品01 は上位の HEARTBEAT が10秒途絶えたら UPSTREAM_LOST（作品01 FR-14）。すぐ起動し直すので途絶は10秒未満の
    はずで、そのときは UPSTREAM_LOST を送らない。実際の途絶の長さを記録する
再起動の前に指令がある場合（v0.2.6 #57、open-questions #6）：
  - 作品03 は起動のたびに cmd_ref を数え直すので、前の起動の cmd_ref と重なる。重複の記憶は作品03 の1回の起動の中だけで
    効く：gw-01 は最初の CMD（GET_STATUS）より前に HEARTBEAT を送り、作品01 はその uptime_ms が減ったのを見て記憶を消す
  - なので GET_STATUS には STATE が返り、前の起動と同じ cmd_ref の SET_FAN_OVERRIDE も新しい指令として実行される
"""

from __future__ import annotations

import itertools
from typing import Any

from tests.conftest import Running
from tests.support.app01 import send_request
from tests.support.checks import (
    GATEWAY,
    UART_DEVICE,
    UART_EVENT_UPSTREAM_LOST,
    acl_denials,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    boot_events,
    states,
    wait_boot,
    wait_final_request_ack,
    wait_online,
    wait_record,
)
from tests.support.observer import Record, by_kind

LOG = "mcu-c-01.jsonl"
LWT_TIMEOUT_S = 5.0  # SIGKILL で TCP が閉じるので Mosquitto はすぐ LWT を出す
GW_BOOT_TIMEOUT_S = 15.0
UPSTREAM_LOST_AFTER_MS = 10_000  # 作品01 FR-14
REQUEST_TIMEOUT_S = 10.0
UART_OP_GET_STATUS = 0x10  # 第7章 op
UART_OP_SET_FAN_OVERRIDE = 0x01
HEARTBEAT_S = 1.0  # 第7章：HEARTBEAT は双方向1秒周期
GET_STATUS_LONGEST_S = 8.0  # v0.2.6 #56：STATE が返れば最長8秒で online
MARGIN_S = 1.5
RECOVERY_LIMIT_S = HEARTBEAT_S + GET_STATUS_LONGEST_S + MARGIN_S


def mcu_live(records: list[Record]) -> list[Record]:
    return [
        r
        for r in records
        if r.topic_device == UART_DEVICE and r.topic_kind != "cmd" and not r.retain and r.raw
    ]


def gw_states(records: list[Record], status: str) -> list[Record]:
    return [
        r for r in by_kind(records, GATEWAY, "state") if r.raw and r.payload.get("status") == status
    ]


def restart_gw(running: Running, signal: str) -> dict[str, Any]:
    """gw-01 を signal で止め、offline の state を見届けてからすぐ起動し直す。観測した記録と時刻を返す。"""
    wait_online(running, UART_DEVICE)
    last_mcu_state = states(running.observer.records, UART_DEVICE, "online")[-1]
    stopped = running.system.stop(GATEWAY, signal)
    offline = wait_record(
        running,
        lambda rs: gw_states(after(rs, stopped), "offline"),
        LWT_TIMEOUT_S,
        f"gw-01 の offline（{signal}）",
    )
    started = running.system.start(GATEWAY)
    online = wait_record(
        running,
        lambda rs: gw_states(after(rs, stopped), "online"),
        GW_BOOT_TIMEOUT_S,
        "起動し直した gw-01 の online",
    )
    boot = wait_record(
        running,
        lambda rs: boot_events(after(rs, stopped), GATEWAY),
        GW_BOOT_TIMEOUT_S,
        "起動し直した gw-01 の BOOT",
    )
    mcu_online = wait_record(
        running,
        lambda rs: states(after(rs, stopped), UART_DEVICE, "online"),
        GW_BOOT_TIMEOUT_S + RECOVERY_LIMIT_S,
        "gw-01 を起動し直したあとの mcu-c-01 の online",
    )
    # 上限は gw-01 が UART を開いてから（proc.sh の start は uart_link_up まで待つ）HEARTBEAT の周期＋最長8秒（#56）
    assert mcu_online.received_mono - started <= RECOVERY_LIMIT_S, (
        mcu_online.received_mono - started
    )
    running.report.setdefault("windows", []).append([stopped, mcu_online.received_mono])
    return {
        "stopped": stopped,
        "started": started,
        "offline": offline,
        "online": online,
        "boot": boot,
        "mcu_online": mcu_online,
        "last_mcu_state": last_mcu_state,
    }


def check_gw_boot(running: Running, r: dict[str, Any], reason: str, platform_reason: str) -> None:
    boots = boot_events(after(running.observer.records, r["stopped"]), GATEWAY)
    assert len(boots) == 1, [b.to_json() for b in boots]
    boot, online = r["boot"], r["online"]
    assert online.index < boot.index, (online.to_json(), boot.to_json())
    assert boot.message["boot_id"] == online.message["boot_id"], (online.to_json(), boot.to_json())
    old_boot_id = r["offline"].message["boot_id"]
    assert boot.message["boot_id"] != old_boot_id, "gw-01 の boot_id が変わっていない"
    detail = boot.payload.get("detail") or {}
    assert detail.get("reset_reason") == reason, boot.to_json()
    assert detail.get("platform_reason") == platform_reason, (
        boot.to_json()
    )  # 作品03 詳細設計 第4章の表


def mcu_return(running: Running, r: dict[str, Any]) -> dict[str, Any]:
    """mcu-c-01 がどう online に戻ったか（GET_STATUS を求めたか）と、作品01 から見た上位の途絶。"""
    stopped, started, mcu_online = r["stopped"], r["started"], r["mcu_online"]
    relay = running.system.jsonl("uart-relay.jsonl")
    get_status = [
        e
        for e in relay
        if e["event"] == "frame"
        and e.get("type") == "CMD"
        and e.get("op") == UART_OP_GET_STATUS
        and stopped <= e["mono"] <= mcu_online.received_mono
    ]
    # 作品01 のログ：受けた HEARTBEAT の間隔の最大（gw-01 が止まっていた間）
    rows = running.system.jsonl(LOG)
    rx_hb = [
        row["t_ms"] for row in rows if row.get("kind") == "rx" and row.get("type") == "HEARTBEAT"
    ]
    max_gap_ms = max((b - a for a, b in itertools.pairwise(rx_hb)), default=0)
    return {
        "get_status_frames": [
            {k: e.get(k) for k in ("status", "cmd_ref", "mono")} for e in get_status
        ],
        "mcu_online_after_gw_start_s": round(mcu_online.received_mono - started, 2),
        "mcu_online_seq": mcu_online.message["seq"],
        "mcu_c_01_max_heartbeat_gap_ms": max_gap_ms,
    }


def test_sigkill_lwt_then_boot_watchdog(running: Running) -> None:
    wait_online(running, GATEWAY)
    wait_boot(running, GATEWAY)
    r = restart_gw(running, "KILL")
    # LWT：gw-01 の offline。mcu-c-01 の最後の state は bridged_by gw-01（受信側は状態不明として扱う。第5章）
    assert r["last_mcu_state"].payload.get("bridged_by") == GATEWAY, r["last_mcu_state"].to_json()
    # 止まっている間 mcu-c-01 名義の電文は出ない。窓は gw-01 の LWT（offline）から起動し直すまで：SIGKILL の直前に
    # gw-01 が発行した電文は、ブローカーには LWT より先に届き、観測者にも LWT より先に届く（同じ接続の順序）。
    # SIGKILL を送った時刻から数えると、その直前に発行されて届く途中の電文を拾ってしまう（P5 の CI で1回あった）
    down = [
        x
        for x in mcu_live(running.observer.records)
        if x.index > r["offline"].index and x.received_mono < r["started"]
    ]
    assert not down, [x.to_json() for x in down[:3]]
    check_gw_boot(running, r, "watchdog", "same_os_boot")
    ret = mcu_return(running, r)
    assert (
        r["mcu_online"].message["boot_id"] == r["last_mcu_state"].message["boot_id"]
    )  # 作品01 は起動し直していない
    running.report["sigkill"] = {
        "gw_down_s": round(r["started"] - r["stopped"], 2),
        "lwt_after_kill_s": round(r["offline"].received_mono - r["stopped"], 2),
        "gw_boot_detail": r["boot"].payload.get("detail"),
        **ret,
    }


def test_sigterm_boot_software(running: Running) -> None:
    r = restart_gw(running, "TERM")
    check_gw_boot(running, r, "software", "clean_shutdown_marker")
    ret = mcu_return(running, r)
    running.report["sigterm"] = {
        "gw_down_s": round(r["started"] - r["stopped"], 2),
        "offline_after_term_s": round(r["offline"].received_mono - r["stopped"], 2),
        "gw_boot_detail": r["boot"].payload.get("detail"),
        **ret,
    }


def manual_fan(running: Running, broker: Any, level: int) -> list[Record]:
    request_id = send_request(
        broker,
        {
            "kind": "manual",
            "target": UART_DEVICE,
            "op": "set_actuator",
            "args": {"id": "fan_main", "level": level},
            "lease_s": 60,
        },
    )
    return wait_final_request_ack(running, request_id, REQUEST_TIMEOUT_S)


def uart_cmds(running: Running) -> list[dict[str, Any]]:
    return [
        row
        for row in running.system.jsonl(LOG)
        if row.get("kind") == "rx" and row.get("type") == "CMD"
    ]


def test_command_before_restart_is_not_mistaken_for_duplicate(
    running: Running, broker: Any
) -> None:
    """v0.2.6 #57：gw-01 の再起動の前の指令と cmd_ref が重なっても、起動し直した gw-01 の指令は新しい指令として実行される。"""
    wait_online(running, UART_DEVICE)
    for level in (400, 500):
        acks = manual_fan(running, broker, level)
        assert acks[-1].payload["status"] == "done", [a.to_json() for a in acks]
    before = uart_cmds(running)
    old_refs = {int(row["fields"]["cmd_ref"]) for row in before}
    last_old_t = before[-1]["t_ms"]
    r = restart_gw(running, "TERM")
    check_gw_boot(running, r, "software", "clean_shutdown_marker")
    acks = manual_fan(running, broker, 700)

    rows = [row for row in running.system.jsonl(LOG) if row["t_ms"] > last_old_t]
    new_cmds = [row for row in rows if row.get("kind") == "rx" and row.get("type") == "CMD"]
    # gw-01 は最初の CMD より前に HEARTBEAT を送り、その uptime_ms は前の起動の最後の値より小さい（#57）
    first_cmd = new_cmds[0]
    hb = [
        row
        for row in running.system.jsonl(LOG)
        if row.get("kind") == "rx" and row.get("type") == "HEARTBEAT"
    ]
    old_hb = [h for h in hb if h["t_ms"] <= last_old_t]
    new_hb = [h for h in hb if last_old_t < h["t_ms"] <= first_cmd["t_ms"]]
    restarted_hb = [
        h for h in new_hb if h["fields"]["uptime_ms"] < old_hb[-1]["fields"]["uptime_ms"]
    ]
    assert restarted_hb, (old_hb[-1:], new_hb[:5], first_cmd)
    # 最初の CMD は GET_STATUS。前の起動と同じ cmd_ref でも、作品01 は ACK（done）のあと STATE を返す
    assert int(first_cmd["fields"]["op"]) == UART_OP_GET_STATUS, first_cmd
    assert int(first_cmd["fields"]["cmd_ref"]) in old_refs, (first_cmd, old_refs)
    after_cmd = [
        row for row in rows if row.get("kind") == "tx" and row["t_ms"] >= first_cmd["t_ms"]
    ]
    assert [row["type"] for row in after_cmd[:2]] in (["ACK", "STATE"], ["STATE", "ACK"]), (
        after_cmd[:3]
    )
    # 起動し直したあとの SET_FAN_OVERRIDE も、前の起動と同じ cmd_ref で実行される（applied 700、ファンが 700）
    fan_cmds = [row for row in new_cmds if int(row["fields"]["op"]) == UART_OP_SET_FAN_OVERRIDE]
    assert len(fan_cmds) == 1 and int(fan_cmds[0]["fields"]["cmd_ref"]) in old_refs, (
        fan_cmds,
        old_refs,
    )
    assert acks[-1].payload["status"] == "done", [a.to_json() for a in acks]
    cmd_acks = [
        a
        for a in by_kind(running.observer.records, UART_DEVICE, "cmd/ack")
        if a.payload.get("cmd_id") == acks[-1].payload.get("cmd_id")
    ]
    assert cmd_acks and cmd_acks[-1].payload.get("applied") == {"level": 700}, [
        a.to_json() for a in cmd_acks
    ]
    fan = [
        row
        for row in running.system.jsonl(LOG)
        if row.get("kind") == "fan" and row["t_ms"] >= fan_cmds[0]["t_ms"]
    ]
    assert fan and fan[0]["pm"] == 700, fan[:3]
    running.report["command_before_restart"] = {
        "old_cmd_refs": sorted(old_refs),
        "first_cmd_after_restart": first_cmd["fields"],
        "fan_cmd_ref_after_restart": fan_cmds[0]["fields"]["cmd_ref"],
        "mcu_online_after_gw_start_s": round(r["mcu_online"].received_mono - r["started"], 2),
    }


def test_mcu_c_01_kept_running_and_common_checks(running: Running) -> None:
    """作品01 は gw-01 の再起動の間も動き続け（boot_id は1つ）、上位の途絶が10秒未満なので UPSTREAM_LOST を送らない。
    全メッセージが Schema に適合し、重複がない。mcu-c-01 の欠番は gw-01 の再起動の窓（止めてから mcu-c-01 が
    online に戻るまで。止まっている間と STATE待ち（第7章）で捨てたもの）の中だけ。ACL の拒否もない。"""
    rows = running.system.jsonl(LOG)
    assert len([row for row in rows if row.get("kind") == "boot"]) == 1
    lost = [
        row
        for row in rows
        if row.get("kind") == "tx"
        and row.get("type") == "EVENT"
        and int(row["fields"]["code"]) == UART_EVENT_UPSTREAM_LOST
    ]
    gaps_ms = [
        running.report[k]["mcu_c_01_max_heartbeat_gap_ms"]
        for k in ("sigkill", "sigterm")
        if k in running.report
    ]
    assert all(g < UPSTREAM_LOST_AFTER_MS for g in gaps_ms), gaps_ms
    assert not lost, lost
    assert_schema_and_topics(running.observer.records)
    gaps = assert_no_duplicates_and_increasing(running.observer.records)
    # 欠番の窓：止めた時刻〜mcu-c-01 の online。その前後に届いた seq の間にある欠番だけを許す
    windows = running.report.get("windows", [])
    for key, missing in gaps.items():
        if not key.startswith(UART_DEVICE + "/"):
            continue
        kind = key.split("/", 2)[2]
        seqs = [
            (x.received_mono, int(x.message["seq"]))
            for x in mcu_live(running.observer.records)
            if x.message and x.topic_kind == kind
        ]
        allowed: set[int] = set()
        for lo, hi in windows:
            before = max((s for t, s in seqs if t < lo), default=-1)
            after_ = min((s for t, s in seqs if t >= hi), default=before)
            allowed |= set(range(before + 1, after_))
        assert set(missing) <= allowed, (key, sorted(set(missing) - allowed))
    assert not acl_denials(running.system.mosquitto_log())
    running.report["gaps"] = gaps
