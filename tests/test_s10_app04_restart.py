"""S10 作品04 の再起動：保持中の異常終了、正常停止からの起動、区間（window）のスケジュールの途中の異常終了。

期待値の根拠は iot-common-spec v0.2.8 の節・決定番号と、作品04 の詳細設計（第3章 起動と停止、第6章 保持、第7章 スケジュール）。
状態ディレクトリと DB はこのシナリオの中で使い続け、作品04 を起動し直す（scripts/up.sh が初めに空にする）。
- 保持中に SIGKILL：作品04 の送り直しが止まり、作品03 は request のリースを更新しない（v0.2.7 #59）ので、最後の request の
  cmd/ack から lease_s（60秒）で led_grow が 0・none に戻る。起動し直すと state(online) → BOOT（watchdog・same_os_boot）、
  その保持は ended（restarted）で、再開しない（作品04 詳細設計 第3章・第6章）
- SIGTERM で止めて起動し直すと BOOT は software・clean_shutdown_marker（作品04 詳細設計 第3章）
- window のスケジュール：最初に、2分ほど先の分から3分の区間（fan_main 600）を作っておき（待ち時間を保持の試験と重ねる）、
  区間の途中で SIGKILL して起動し直す。作品04 は次の送り直しの時刻
  （S＋k×20秒 ≥ 現在）から続け、request_id は schedule_request_id(schedule_id, planned_at)（第4章、作品04 詳細設計 第7章）。
  同じ request_id の cmd は作品03 で1回だけ（第4章の重複排除）。最後にスケジュールを消すと、まだ送っていない次の時刻の
  planned_at で release を送る（作品04 OQ-18）
"""

from __future__ import annotations

import itertools
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from iotspec.ids import schedule_request_id

from tests.conftest import Running
from tests.support.checks import (
    APP,
    MQTT_DEVICE,
    acl_denials,
    actuator_levels,
    after,
    assert_no_duplicates_and_increasing,
    assert_schema_and_topics,
    boot_events,
    cmd_acks,
    cmds_to,
    live,
    states,
    wait_final_request_ack,
    wait_online,
    wait_record,
)
from tests.support.observer import Record

START_APP04 = True
TOKYO = ZoneInfo("Asia/Tokyo")
LEASE_S = 60  # 作品04 の保持・window の lease_s（詳細設計 第6章・第7章）
RENEW_S = 20  # 送り直しの間隔
HOLD_LEVEL = 400
WINDOW_ACTUATOR = "fan_main"  # 保持の試験（led_grow）と重ならない出力
WINDOW_LEVEL = 600
WINDOW_MINUTES = 3
WINDOW_LEAD_S = 120  # 区間の始まりまでの最小の間（保持と正常停止の試験の時間。途中で作ると次の回まで待つ：作品04 OQ-19）
TELEMETRY_PERIOD_S = 1.0
MARGIN_S = 1.5
REQUEST_TIMEOUT_S = 10.0
RESTART_TIMEOUT_S = 30.0
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def app_requests(records: list[Record]) -> list[Record]:
    """app-01 が発行した request（第2章：トピックは発信元）。"""
    return [r for r in live(records) if r.is_kind(APP, "request")]


def cmds_for(records: list[Record], request_id: str) -> list[Record]:
    return [
        c
        for c in cmds_to(records, MQTT_DEVICE)
        if (c.payload.get("origin") or {}).get("ref") == request_id
    ]


def boot_after(running: Running, mono: float) -> Record:
    found: list[Record] = running.observer.wait_for(
        lambda rs: [b for b in boot_events(rs, APP) if b.received_mono >= mono],
        RESTART_TIMEOUT_S,
        "起動し直した app-01 の BOOT",
    )
    return found[0]


def online_after(running: Running, mono: float) -> Record:
    return wait_record(
        running,
        lambda rs: states(after(rs, mono), APP, "online"),
        RESTART_TIMEOUT_S,
        "起動し直した app-01 の online",
    )


def test_create_window_schedule(running: Running) -> None:
    """window のスケジュールを先に作る（区間の始まりは WINDOW_LEAD_S 以上先の分）。確かめるのは最後の試験。"""
    app04 = running.app04
    wait_online(running, APP)
    start, end = window_times(datetime.now(UTC))
    created = app04.create_schedule(
        {
            "name": "iotsi window",
            "enabled": True,
            "mode": "window",
            "trigger": {
                "days": DAYS,
                "start": start.strftime("%H:%M"),
                "end": end.strftime("%H:%M"),
            },
            "action": {"target": MQTT_DEVICE, "actuator": WINDOW_ACTUATOR, "level": WINDOW_LEVEL},
        }
    )
    assert created["next_at"] is not None and datetime.fromisoformat(created["next_at"]) == start, (
        created
    )
    running.report["window_schedule"] = {
        "id": int(created["id"]),
        "start": start.isoformat(),
        "end": end.isoformat(),
    }


def test_kill_during_hold_lets_the_lease_expire(running: Running) -> None:
    app04 = running.app04
    wait_online(running, APP)
    wait_online(running, MQTT_DEVICE)
    begin = time.monotonic()
    started = app04.start_hold(
        MQTT_DEVICE, "led_grow", HOLD_LEVEL, datetime.now(UTC) + timedelta(minutes=10)
    )
    hold_id = int(started["id"])

    # 2回目の送り直し（開始から20秒）の cmd/ack を見てから SIGKILL する
    def holding(rs: list[Record]) -> list[Record]:
        return [r for r in app_requests(after(rs, begin)) if r.payload.get("kind") == "manual"]

    def renewed(rs: list[Record]) -> list[Record]:
        sent = holding(rs)
        if len(sent) < 2:
            return []
        return [
            a
            for c in cmds_for(rs, sent[1].payload["request_id"])
            for a in cmd_acks(rs, MQTT_DEVICE, c.payload["cmd_id"])
        ]

    last_ack = wait_record(running, renewed, RENEW_S + REQUEST_TIMEOUT_S, "送り直しの cmd/ack")
    assert last_ack.payload["status"] == "done", last_ack.to_json()
    killed = app04.stop("KILL")
    wait_record(
        running,
        lambda rs: states(after(rs, killed), APP, "offline"),
        10,
        "app-01 の LWT（offline）",
    )
    sent = holding(running.observer.records)
    assert len(sent) == 2, [r.to_json() for r in sent]
    assert len({r.payload["request_id"] for r in sent}) == 2
    # 作品03 は更新しない：最後の cmd/ack から lease_s で 0・none（v0.2.7 #59）
    back = wait_record(
        running,
        lambda rs: [
            r
            for r, lv, o in actuator_levels(
                after(rs, last_ack.received_mono), MQTT_DEVICE, "led_grow"
            )
            if o != "manual"
        ],
        LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S + 5,
        "リースの期限で led_grow が manual でなくなる",
    )
    expired_after = back.received_mono - last_ack.received_mono
    assert LEASE_S - 0.2 <= expired_after <= LEASE_S + TELEMETRY_PERIOD_S + MARGIN_S, expired_after
    level, owner = next((lv, o) for r, lv, o in actuator_levels([back], MQTT_DEVICE, "led_grow"))
    assert (level, owner) == (0, "none"), (level, owner)
    later_cmds = [
        c
        for c in cmds_to(after(running.observer.records, killed), MQTT_DEVICE, "led_grow")
        if c.received_mono <= back.received_mono
    ]
    assert not later_cmds, [c.to_json() for c in later_cmds]
    assert len(holding(running.observer.records)) == 2  # 止まっている間は出ない

    # 起動し直す：online → BOOT（watchdog・same_os_boot）。保持は ended（restarted）で再開しない
    restarted = time.monotonic()
    app04.start()
    online = online_after(running, restarted)
    boot = boot_after(running, restarted)
    assert online.index < boot.index
    assert boot.payload["detail"] == {
        "reset_reason": "watchdog",
        "platform_reason": "same_os_boot",
    }, boot.to_json()
    hold = app04.hold(hold_id)
    assert (hold["status"], hold["end_reason"]) == ("ended", "restarted"), hold
    running.report["hold_kill"] = {
        "expired_after_last_ack_s": round(expired_after, 2),
        "boot_after_restart": boot.payload["detail"],
        "hold": {k: hold[k] for k in ("status", "end_reason")},
    }
    running.report["restart_mono"] = restarted


def test_sigterm_then_start_is_software(running: Running) -> None:
    app04 = running.app04
    stopped = app04.stop("TERM")
    offline = wait_record(
        running,
        lambda rs: states(after(rs, stopped), APP, "offline"),
        10,
        "正常停止の state(offline)",
    )
    restarted = time.monotonic()
    app04.start()
    boot = boot_after(running, restarted)
    assert boot.payload["detail"] == {
        "reset_reason": "software",
        "platform_reason": "clean_shutdown_marker",
    }, boot.to_json()
    assert offline.message is not None and boot.message is not None
    assert boot.message["boot_id"] != offline.message["boot_id"]
    running.report["sigterm_boot"] = boot.payload["detail"]


def window_times(now: datetime) -> tuple[datetime, datetime]:
    """次の分から WINDOW_MINUTES 分の区間（Asia/Tokyo）。日をまたぐ区間は作れない（作品04 詳細設計 第7章）ので、
    その日の終わりに近ければ翌日の 00:00 から始める。"""
    local = now.astimezone(TOKYO)
    start = local.replace(second=0, microsecond=0) + timedelta(minutes=1)
    while (start - local).total_seconds() < WINDOW_LEAD_S:
        start += timedelta(minutes=1)
    end = start + timedelta(minutes=WINDOW_MINUTES)
    if end.date() != start.date():
        start = (start + timedelta(days=1)).replace(hour=0, minute=0)
        end = start + timedelta(minutes=WINDOW_MINUTES)
    return start, end


def test_window_resumes_with_the_same_request_ids_after_kill(running: Running) -> None:
    app04 = running.app04
    wait_online(running, MQTT_DEVICE)
    window = running.report["window_schedule"]
    schedule_id = int(window["id"])
    start, end = datetime.fromisoformat(window["start"]), datetime.fromisoformat(window["end"])
    slots = {}
    k = 0
    while start + timedelta(seconds=k * RENEW_S) < end:
        planned = (start + timedelta(seconds=k * RENEW_S)).astimezone(UTC)
        slots[schedule_request_id(schedule_id, planned)] = (k, planned)
        k += 1
    begin_mono = time.monotonic() + (start - datetime.now(UTC)).total_seconds()

    def scheduled(rs: list[Record]) -> list[Record]:
        return [r for r in app_requests(rs) if r.payload.get("kind") == "schedule"]

    # k = 0 と k = 1 の cmd/ack を見てから SIGKILL する（前の試験が長引いたときは、もっと後の回のあとになる）
    def second_done(rs: list[Record]) -> list[Record]:
        sent = scheduled(rs)
        if len(sent) < 2:
            return []
        return [
            a
            for c in cmds_for(rs, sent[1].payload["request_id"])
            for a in cmd_acks(rs, MQTT_DEVICE, c.payload["cmd_id"])
        ]

    wait_record(
        running,
        second_done,
        max(begin_mono - time.monotonic(), 0) + RENEW_S + REQUEST_TIMEOUT_S + 5,
        "window の2回目の cmd/ack",
    )
    killed = app04.stop("KILL")
    restarted = time.monotonic()
    app04.start()
    boot_after(running, restarted)
    # 起動し直したあと、次の送り直しの時刻から続ける。2回分見る
    wait_record(
        running,
        lambda rs: (
            resumed
            if len(resumed := [r for r in scheduled(rs) if r.received_mono > restarted]) >= 2
            else []
        ),
        2 * RENEW_S + REQUEST_TIMEOUT_S,
        "起動し直したあとの window の送り直し2回",
    )
    app04.delete_schedule(schedule_id)
    release = wait_record(
        running,
        lambda rs: [r for r in scheduled(after(rs, restarted)) if r.payload["op"] == "release"],
        REQUEST_TIMEOUT_S,
        "スケジュールを消したあとの release",
    )
    released = wait_final_request_ack(running, release.payload["request_id"], REQUEST_TIMEOUT_S)
    assert released[-1].payload["status"] == "done", [a.to_json() for a in released]

    sent = scheduled(running.observer.records)
    seen: list[dict[str, Any]] = []
    for r in sent:
        request_id = r.payload["request_id"]
        assert request_id in slots, (r.to_json(), slots)
        k, planned = slots[request_id]
        schedule = r.payload["schedule"]
        assert (
            schedule["id"] == schedule_id
            and datetime.fromisoformat(schedule["planned_at"]) == planned
        ), r.to_json()
        before_kill = r.received_mono < killed
        seen.append({"k": k, "op": r.payload["op"], "before_kill": before_kill})
        if r.payload["op"] == "set_actuator":
            assert r.payload["args"] == {"id": WINDOW_ACTUATOR, "level": WINDOW_LEVEL}, r.to_json()
            assert r.payload["lease_s"] == LEASE_S, r.to_json()
    sets = [s for s in seen if s["op"] == "set_actuator"]
    ks = [s["k"] for s in sets]
    assert ks == sorted(ks) and len(ks) == len(set(ks)), seen  # 同じ回を2度送らない
    before = [s["k"] for s in sets if s["before_kill"]]
    assert len(before) >= 2 and before == list(range(len(before))), seen
    resumed = [s["k"] for s in sets if not s["before_kill"]]
    assert resumed and resumed[0] >= len(before), seen
    restart_k = (restarted - begin_mono) / RENEW_S
    assert resumed[0] >= restart_k - 0.5, (
        resumed,
        restart_k,
    )  # 止まっていた間の回はまとめて送らない
    assert all(b - a == 1 for a, b in itertools.pairwise(resumed)), seen
    release_k = slots[release.payload["request_id"]][0]
    assert release_k == resumed[-1] + 1, (
        release_k,
        seen,
    )  # まだ送っていない次の時刻（作品04 OQ-18）
    # 同じ request_id の cmd は作品03 で1回だけ
    for r in sent:
        cmds = cmds_for(running.observer.records, r.payload["request_id"])
        assert len(cmds) == 1, [c.to_json() for c in cmds]
    held = [
        (lv, o)
        for rec, lv, o in actuator_levels(running.observer.records, MQTT_DEVICE, WINDOW_ACTUATOR)
        if killed <= rec.received_mono < release.received_mono
    ]
    assert held and set(held) == {(WINDOW_LEVEL, "schedule")}, sorted(set(held))
    running.report["window"] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "sent": seen,
        "restart_after_start_s": round(restarted - begin_mono, 2),
    }


def test_common_checks(running: Running) -> None:
    """全メッセージが Schema に適合し、重複がなく、ACL の拒否がない。保持は再起動のあとに再開していない。"""
    assert_schema_and_topics(running.observer.records)
    assert_no_duplicates_and_increasing(running.observer.records)
    assert not acl_denials(running.system.mosquitto_log())
    restarted = running.report["restart_mono"]
    hold_requests = [
        r
        for r in app_requests(after(running.observer.records, restarted))
        if r.payload.get("kind") == "manual"
    ]
    assert not hold_requests, [r.to_json() for r in hold_requests]
