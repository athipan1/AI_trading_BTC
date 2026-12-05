"use client";

import { useEffect, useState } from "react";

const OPERATIONS_URL = "/api/trading-runtime?resource=runtime-operations";
const REFRESH_MS = 10_000;
const TIMEOUT_MS = 8_000;
type Locale = "th" | "en";
type Event = {
  at: string;
  service: string;
  kind: string;
  id?: number | null;
  reason?: string;
  duration_seconds?: number | null;
  delivery?: string;
  result?: string;
};
type Source = {
  freshness: string;
  enabled: boolean | null;
  run_requested: boolean | null;
  checked_at: string | null;
  check_age_seconds: number | null;
  history: Event[];
};
type Operations = {
  schema_version: number;
  generated_at: string;
  read_only: boolean;
  trade_execution: boolean;
  promotion_allowed: boolean;
  health: Source & {
    summary: { total: number; healthy: number | null; active_incidents: number | null };
    services: {
      service: string; observed: string; incident_id: number | null;
      incident_at: string | null; bad: number | null; good: number | null;
    }[];
  };
  recovery: Source & {
    policy: { cooldown_seconds: number; window_seconds: number; max_attempts: number };
    targets: {
      service: string; observed: string; latched: boolean | null;
      attempts_in_window: number | null; max_attempts: number;
      cooldown_remaining_seconds: number | null; last_attempt_at: string | null;
      clock_or_budget_uncertain: boolean;
    }[];
  };
};

const TH: Record<string, string> = {
  FRESH: "ข้อมูลล่าสุด", STALE: "ข้อมูลเก่า", UNAVAILABLE: "ไม่พร้อมใช้งาน",
  NOT_CONFIGURED: "ยังไม่ได้ตั้งค่า", WAITING_FOR_CHECK: "รอการตรวจสอบ",
  STOPPED_REQUESTED: "สั่งหยุดแล้ว", DISABLED: "ปิดใช้งาน",
  HEALTHY: "ปกติ", UNKNOWN: "ไม่ทราบ", LEASE_ACTIVE: "พบ Lease",
  REQUESTED_DEAD: "Worker หาย", NOT_REQUESTED: "ไม่ได้สั่งให้ทำงาน",
  INCIDENT: "เหตุขัดข้อง", RECOVERY: "ฟื้นตัว", START_ATTEMPT: "ลองเริ่ม Worker",
  START_ACCEPTED: "รับคำสั่งเริ่ม", START_FAILED: "เริ่มไม่สำเร็จ",
  START_REFUSED: "ปฏิเสธการเริ่ม", ESCALATION: "แจ้งผู้ควบคุม",
  OPERATOR_RESET: "ผู้ควบคุมรีเซ็ต", CONFIRMED: "ยืนยันการส่ง",
  UNCONFIRMED: "ยังไม่ยืนยัน", NOT_APPLICABLE: "ไม่เกี่ยวข้อง",
  ATTEMPTING: "กำลังดำเนินการ", PENDING: "รอดำเนินการ", RESET: "รีเซ็ต",
};
const SERVICES_TH: Record<string, string> = {
  "spot-auto": "Spot Auto", "futures-short": "Futures Short",
  "spot-monitor": "ติดตาม Spot", "hermes3d-sidecar": "Hermes3D Sidecar",
  "trading-runtime": "Trading Runtime", "phase562-scheduler": "ตัวจัดตาราง Research",
  "runtime-api": "Runtime API", "hermes3d-office": "Hermes3D Office",
  "trusted-exporter": "Trusted Exporter", "restricted-client": "Restricted AI",
  "health-monitor": "Health Monitor",
};
const stamp = (value: string | null, locale: Locale) => {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString(locale === "th" ? "th-TH" : "en-GB");
};
const seconds = (value: number | null | undefined) => value == null ? "—" : value + "s";
const tone = (value: string, fresh: boolean) => !fresh ? "text-slate-300" :
  ["FRESH", "HEALTHY", "LEASE_ACTIVE", "CONFIRMED"].includes(value) ? "text-emerald-300" :
    ["DISABLED", "NOT_REQUESTED", "STOPPED_REQUESTED"].includes(value) ? "text-slate-300" : "text-amber-200";

function History({ rows, locale, recovery }: { rows: Event[]; locale: Locale; recovery: boolean }) {
  const th = locale === "th";
  const t = (value: string) => th ? TH[value] ?? value : value;
  return (
    <section className="space-y-1 border-t border-cyan-300/20 pt-2" data-runtime-history={recovery ? "recovery" : "incident"}>
      <h3 className="font-semibold">{recovery ? (th ? "ประวัติการกู้คืน" : "Recovery history") : (th ? "ประวัติเหตุขัดข้อง" : "Incident history")}</h3>
      <div className="text-cyan-100/55">{th ? "ล่าสุดไม่เกิน 20 รายการ · ข้อมูลย้อนหลัง" : "Latest 20 records · historical evidence"}</div>
      {!rows.length ? <div className="text-cyan-100/55">{th ? "ไม่มีรายการที่อ่านได้" : "No readable records"}</div> : null}
      {[...rows].reverse().map((row, index) => (
        <div key={row.at + row.service + row.kind + index} className="min-w-0 break-words rounded border border-cyan-300/15 p-2">
          <div className="flex flex-wrap justify-between gap-1">
            <strong>{t(row.kind)} {row.id != null ? "#" + row.id : ""}</strong>
            <span className="text-cyan-100/60">{stamp(row.at, locale)}</span>
          </div>
          <div>{th ? SERVICES_TH[row.service] ?? row.service : row.service}</div>
          {row.reason ? <div>{row.reason}</div> : null}
          {row.duration_seconds != null ? <div>{th ? "ระยะเวลา" : "Duration"}: {seconds(row.duration_seconds)}</div> : null}
          {row.delivery ? <div className={tone(row.delivery, true)}>Discord: {t(row.delivery)} · {row.delivery}</div> : null}
          {row.result ? <div>{t(row.result)} · {row.result}</div> : null}
        </div>
      ))}
    </section>
  );
}

export function RuntimeOperationsPanel({ locale }: { locale: Locale }) {
  const [data, setData] = useState<Operations | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const th = locale === "th";
  const t = (value: string) => th ? TH[value] ?? value : value;

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    const refresh = async () => {
      controller = new AbortController();
      const timeout = window.setTimeout(() => controller?.abort(), TIMEOUT_MS);
      try {
        const response = await fetch(OPERATIONS_URL, {
          method: "GET", cache: "no-store", signal: controller.signal,
        });
        if (!response.ok) throw new Error("runtime operations unavailable");
        const value = await response.json() as Operations;
        if (value.schema_version !== 1 || value.read_only !== true ||
            value.trade_execution !== false || value.promotion_allowed !== false ||
            !Array.isArray(value.health?.services) || !Array.isArray(value.recovery?.targets) ||
            !Array.isArray(value.health?.history) || !Array.isArray(value.recovery?.history)) {
          throw new Error("invalid runtime operations contract");
        }
        if (active) {
          setData(value);
          setStatus("ready");
        }
      } catch {
        if (active) {
          setData(null);
          setStatus("error");
        }
      } finally {
        window.clearTimeout(timeout);
        if (active) timer = window.setTimeout(() => void refresh(), REFRESH_MS);
      }
    };
    void refresh();
    return () => {
      active = false;
      controller?.abort();
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, []);

  const health = data?.health;
  const recovery = data?.recovery;
  const healthFresh = health?.freshness === "FRESH";
  const recoveryFresh = recovery?.freshness === "FRESH";
  return (
    <section data-runtime-operations-panel className="min-w-0 space-y-3 break-words" aria-label={th ? "ศูนย์ปฏิบัติการระบบ" : "Runtime operations"}>
      <h2 className="text-sm font-semibold">{th ? "ศูนย์ปฏิบัติการระบบ" : "Runtime Operations Center"}</h2>
      <div className="text-cyan-100/60">{th ? "อ่านอย่างเดียว · ไม่อนุญาตให้เทรดหรือเลื่อนขั้น AI" : "Read-only · no trade execution or AI promotion"}</div>
      {status !== "ready" || !health || !recovery ? (
        <div role="status" className="rounded border border-amber-300/30 p-2 text-amber-200">
          {status === "loading" ? (th ? "กำลังโหลด" : "Loading") : (th ? "ไม่สามารถอ่านข้อมูล Runtime" : "Runtime operations unavailable")}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2">
            <div className="rounded border border-cyan-300/25 p-2">
              <div>{th ? "บริการปกติ" : "Healthy services"}</div>
              <strong className="text-lg">{health.summary.healthy ?? "—"}/{health.summary.total}</strong>
            </div>
            <div className="rounded border border-cyan-300/25 p-2">
              <div>{th ? "เหตุขัดข้องที่เปิดอยู่" : "Active incidents"}</div>
              <strong className="text-lg">{health.summary.active_incidents ?? "—"}</strong>
            </div>
          </div>
          <div className="rounded border border-cyan-300/25 p-2">
            <div className="font-semibold">Health Monitor · <span className={tone(health.freshness, healthFresh)}>{t(health.freshness)}</span></div>
            <div>{th ? "ตรวจล่าสุด" : "Last check"}: {stamp(health.checked_at, locale)} · {seconds(health.check_age_seconds)}</div>
          </div>
          {!healthFresh ? <p className="text-amber-200">{th ? "ข้อมูลด้านล่างเป็นสถานะที่บันทึกไว้ ไม่ใช่สถานะปัจจุบัน" : "Rows below are last recorded observations, not current health."}</p> : null}
          <div className="space-y-1" data-runtime-services>
            {health.services.map((row) => (
              <div key={row.service} className="flex flex-wrap items-start justify-between gap-1 rounded border border-cyan-300/15 p-2">
                <span>{th ? SERVICES_TH[row.service] ?? row.service : row.service}</span>
                <strong className={tone(row.observed, healthFresh)}>{t(row.observed)}{row.incident_id != null ? " #" + row.incident_id : ""}</strong>
              </div>
            ))}
          </div>
          <section className="space-y-2 border-t border-cyan-300/20 pt-2" data-runtime-recovery>
            <div className="font-semibold">Recovery Watchdog · <span className={tone(recovery.freshness, recoveryFresh)}>{t(recovery.freshness)}</span></div>
            <div>{th ? "ตรวจล่าสุด" : "Last check"}: {stamp(recovery.checked_at, locale)} · {seconds(recovery.check_age_seconds)}</div>
            <div className="text-cyan-100/60">{th ? "ข้อมูล Heartbeat เท่านั้น ไม่ยืนยันว่า Process ยังมีชีวิต" : "Heartbeat evidence only, not a live process check."}</div>
            {!recoveryFresh ? <div className="text-amber-200">{th ? "ข้อมูลการกู้คืนอาจเก่า" : "Recovery observations may be stale."}</div> : null}
            {recovery.targets.map((row) => (
              <div key={row.service} className="space-y-1 rounded border border-cyan-300/20 p-2">
                <strong>{th ? SERVICES_TH[row.service] ?? row.service : row.service}</strong>
                <div className={tone(row.observed, recoveryFresh)}>{t(row.observed)}</div>
                <div>{th ? "จำนวนครั้งในช่วงหนึ่งชั่วโมง" : "Attempts in rolling hour"}: {recoveryFresh ? row.attempts_in_window ?? "—" : "—"}/{row.max_attempts}</div>
                <div>{th ? "รอ Cooldown" : "Cooldown remaining"}: {recoveryFresh ? seconds(row.cooldown_remaining_seconds) : "—"}</div>
                <div>{th ? "ล็อกการกู้คืน" : "Recovery latched"}: {row.latched == null ? "—" : row.latched ? (th ? "ใช่" : "YES") : (th ? "ไม่" : "NO")}</div>
                {row.clock_or_budget_uncertain ? <div className="text-amber-200">{th ? "เวลา/งบกู้คืนไม่แน่นอน" : "Clock or budget uncertain"}</div> : null}
                <div>{th ? "เริ่มล่าสุดในช่วงหนึ่งชั่วโมง" : "Last attempt in window"}: {stamp(row.last_attempt_at, locale)}</div>
              </div>
            ))}
            <div className="text-cyan-100/60">{th ? "รับคำสั่งเริ่มไม่ได้แปลว่าบริการฟื้นตัวแล้ว" : "START_ACCEPTED is not proof of readiness."}</div>
          </section>
          <History rows={health.history} locale={locale} recovery={false} />
          <History rows={recovery.history} locale={locale} recovery />
        </>
      )}
    </section>
  );
}
