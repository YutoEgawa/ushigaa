from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

if __package__:
    from .kokkai_identity import ReviewRequired, identify, public_id
else:
    from kokkai_identity import ReviewRequired, identify, public_id


FROM_DATE = "2023-01-01"
JST = timezone(timedelta(hours=9))
DEFAULT_LOOKBACK = 180
KOKKAI_API_USER_AGENT = "ushigaa/1.0 (+https://ushigaa.com)"
OUT_PATH = Path("data/kokkai_import_last_batch.json")


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key, value)


def clean(value: object) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\u3000", " ")).strip()


def normalize_name(value: object) -> str:
    value = clean(value)
    value = re.sub(r"\s*\[.*?\]\s*", "", value)
    return value.removesuffix("君").replace(" ", "")


def house_matches(legislator_house: object, api_house: object) -> bool:
    expected = {
        "shugiin": "衆議院",
        "sangiin": "参議院",
    }.get(clean(legislator_house))
    return not expected or clean(api_house) == expected


def meeting_topic(name_of_meeting: str) -> str:
    rules = [
        ("本会議", "本会議"),
        ("議院運営", "議院運営"),
        ("予算委員会", "予算"),
        (("決算", "行政監視"), "決算・行政監視"),
        (("財務金融", "財政金融"), "財政・金融"),
        (("外交", "外務", "安全保障", "防衛", "国際", "政府開発援助"), "外交・安全保障"),
        ("厚生労働", "厚生労働"),
        (("こども", "子育て", "若者"), "こども・子育て"),
        ("法務", "法務"),
        (("文教", "文部科学"), "教育・科学"),
        (("経済産業", "資源エネルギー", "原子力"), "経済産業・エネルギー"),
        (("環境", "持続可能"), "環境"),
        ("農林水産", "農林水産"),
        ("国土交通", "国土交通"),
        ("総務", "総務・地方行政"),
        (("地方創生", "地域活性化", "デジタル", "人工知能"), "地方創生・デジタル"),
        ("消費者", "消費者"),
        (("内閣委員会", "国家基本政策"), "内閣・国家基本政策"),
        ("憲法", "憲法"),
        (("政治改革", "政治倫理", "公職選挙", "選挙制度"), "政治改革・選挙"),
        (("災害", "復興"), "災害・復興"),
        (("拉致", "北朝鮮"), "拉致・北朝鮮"),
        (("沖縄", "北方"), "沖縄・北方"),
        ("情報監視", "情報監視"),
        ("懲罰", "議員規律"),
        ("調査会", "調査会"),
    ]
    for patterns, topic in rules:
        if isinstance(patterns, str):
            patterns = (patterns,)
        if any(pattern in name_of_meeting for pattern in patterns):
            return topic
    return "調査会"


class InvalidImport(ValueError):
    """Only fixed, data-free validation messages belong in this exception."""


def failure_kind(exc):
    if isinstance(exc, InvalidImport):
        return str(exc)
    if isinstance(exc, HTTPError):
        code = ""
        try:
            payload = json.loads(exc.read(4096))
            value = payload.get("code")
            match = re.fullmatch(r"Review speech reassignment: ([0-9]{5}[A-Z0-9]{16}_[0-9]+)",
                                 payload.get("message") or "")
            if value == "P0001" and match:
                return f"Review speech reassignment: {match[1]}"
            if isinstance(value, str) and re.fullmatch(r"PGRST[0-9]{3}|[0-9A-Z]{5}", value):
                code = f" code={value}"
        except Exception:
            pass
        return f"HTTP {exc.code}{code}"
    if isinstance(exc, URLError):
        return "URLError " + type(exc.reason).__name__
    return type(exc).__name__


class RejectDatabaseRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward credentials or turn a database POST into a GET.
        return None


database_open = build_opener(RejectDatabaseRedirects).open


def request_json(request, timeout, *, database=False):
    send = database_open if database else urlopen
    attempts = 4 if request.get_method() == "GET" else 1
    for attempt in range(1, attempts + 1):
        try:
            with send(request, timeout=timeout) as response:
                body = response.read()
                return json.loads(body) if body else []
        except HTTPError as exc:
            if not 500 <= exc.code < 600 or attempt == attempts:
                raise
            reason = f"HTTP {exc.code}"
        except (OSError, http.client.IncompleteRead) as exc:
            if attempt == attempts:
                raise
            reason = failure_kind(exc)
        print(f"retry {'database' if database else 'official'} attempt={attempt} {reason}", flush=True)
        time.sleep(5 * 2 ** (attempt - 1))


class SupabaseRest:
    def __init__(self) -> None:
        supabase_url = os.environ.get("SUPABASE_URL")
        secret_key = os.environ.get("SUPABASE_SECRET_KEY")
        service_role_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        anon_key = os.environ.get("SUPABASE_ANON_KEY")
        if not supabase_url:
            raise InvalidImport("missing database endpoint")
        if os.environ.get("GITHUB_ACTIONS") == "true" and not (secret_key or service_role_key):
            raise InvalidImport("missing database credentials")
        key = secret_key or service_role_key or anon_key
        if not key:
            raise InvalidImport("missing database credentials")
        self.url = supabase_url.rstrip("/")
        self.key = key

    @property
    def read_headers(self) -> dict[str, str]:
        headers = {"apikey": self.key, "Accept": "application/json"}
        if not self.key.startswith(("sb_secret_", "sb_publishable_")):
            headers["Authorization"] = f"Bearer {self.key}"
        return headers

    @property
    def write_headers(self) -> dict[str, str]:
        return {
            **self.read_headers,
            "Content-Type": "application/json",
        }

    def get(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        request = Request(f"{self.url}/rest/v1/{path}?{urlencode(params)}", headers=self.read_headers)
        return request_json(request, 30, database=True)

    def save_changed(self, target: str, rows: list[dict[str, Any]]) -> None:
        request = Request(
            f"{self.url}/rest/v1/rpc/save_kokkai_delta",
            method="POST",
            data=json.dumps({"target": target, "batch": rows}, ensure_ascii=False).encode("utf-8"),
            headers=self.write_headers,
        )
        changed = request_json(request, 60, database=True)
        if type(changed) is not int or not 0 <= changed <= len(rows):
            raise InvalidImport("invalid save result")
        print(f"stage=saved table={target} changed={changed} submitted={len(rows)}", flush=True)

    def post(
        self,
        path: str,
        rows: list[dict[str, Any]],
        on_conflict: str,
        *,
        resolution: str = "ignore-duplicates",
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        request = Request(
            f"{self.url}/rest/v1/{path}?{urlencode({'on_conflict': on_conflict})}",
            method="POST",
            data=json.dumps(rows, ensure_ascii=False).encode("utf-8"),
            headers={
                **self.write_headers,
                "Prefer": f"resolution={resolution},return=representation",
            },
        )
        result = request_json(request, 60, database=True)
        if resolution == "merge-duplicates" and (
            not isinstance(result, list) or len(result) != len(rows)
            or {row[on_conflict] for row in result} != {row[on_conflict] for row in rows}
        ):
            raise InvalidImport("invalid status response")
        return result


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def fetch_json(url: str) -> dict[str, Any]:
    request = Request(url, headers={"User-Agent": KOKKAI_API_USER_AGENT, "Accept": "application/json"})
    return request_json(request, 60)


def active_legislators(client: SupabaseRest, limit: int | None = None) -> list[dict[str, Any]]:
    params = {
        "select": "id,name_kanji,name_kana,house",
        "status": "eq.active",
        "order": "name_kana.asc",
        "limit": str(limit or 1000),
    }
    return client.get("legislators", params)


def latest_import_from_date(client: SupabaseRest, lookback_days: int, today: date) -> str:
    if lookback_days < 0:
        raise InvalidImport("negative lookback")
    print("stage=last successful import", flush=True)
    markers = client.get("kokkai_legislator_import_status", {
        "select": "legislator_id,checked_at,from_date,status",
        "order": "checked_at.desc", "limit": "1000",
    })
    failed = [row for row in markers if row.get("status") == "error"]
    # Even a limited dry run must use the full active roster for the retry window.
    active_ids = {member["id"] for member in active_legislators(client)} if failed else set()
    retry = [parse_date(row["from_date"]) for row in failed if row["legislator_id"] in active_ids]
    markers = [row for row in markers if row.get("status", "success") == "success"]
    if not markers:
        return FROM_DATE
    last = datetime.fromisoformat(markers[0]["checked_at"]).astimezone(JST).date()
    # Replay from the previous successful run's normal window. Never advance
    # based on a meeting row alone, or perpetually reuse a one-off backfill.
    start = min(today, last) - timedelta(days=lookback_days)
    # Compare monthly due dates (JST, day 2), not elapsed days. A delayed
    # run in the next month is normal. Replay the prior range if a slot was missed.
    def scheduled_month(day: date) -> int:
        return day.year * 12 + day.month - int(day.day < 2)

    if scheduled_month(today) - scheduled_month(last) >= 2:
        start = min(start, parse_date(markers[0]["from_date"]))
    return max(parse_date(FROM_DATE), min([start, *retry])).isoformat()


def fetch_meeting_records(legislators, from_date, until, sleep_seconds=5, *, unresolved=None):
    """Resolve namesakes before any batch can be written."""
    members = {}
    names = set()
    namesakes = set()
    pending = {}
    for row in legislators:
        house = {"shugiin": "衆議院", "sangiin": "参議院"}[row["house"]]
        key = house, normalize_name(row["name_kanji"])
        if key[1] in names:
            namesakes.add(key[1])
        names.add(key[1])
        if not key[1] or key in members:
            raise InvalidImport("ambiguous legislator")
        members[key] = row["id"]
    if not members or parse_date(from_date) > parse_date(until):
        raise InvalidImport("invalid roster or date range")
    expected = None
    seen = set()
    records = []
    while True:
        params = {"from": from_date, "until": until, "maximumRecords": 10,
                  "startRecord": len(seen) + 1, "recordPacking": "json"}
        if seen:
            time.sleep(max(5, sleep_seconds))
        print(f"stage=official startRecord={len(seen) + 1}", flush=True)
        data = fetch_json("https://kokkai.ndl.go.jp/api/meeting?" + urlencode(params))
        total = int(data["numberOfRecords"])
        if expected is None:
            expected = total
        page = data.get("meetingRecord") or []
        if total != expected or (not page and total != 0):
            raise InvalidImport("inconsistent meeting count")
        for meeting in page:
            issue = meeting["issueID"]
            if not issue or issue in seen or not from_date <= meeting["date"] <= until:
                raise InvalidImport("invalid meeting")
            seen.add(issue)
            for speech in meeting["speechRecord"]:
                name = normalize_name(speech.get("speaker"))
                if name not in names or speech.get("speakerPosition") is not None or not clean(speech.get("speech")):
                    continue
                if not speech.get("speechID"):
                    raise InvalidImport("missing speech ID")
                try:
                    house = identify(name, meeting["nameOfHouse"], issue, speech, namesake=name in namesakes)
                except ReviewRequired:
                    pending.setdefault(name, set()).add(public_id(speech))
                    continue
                member_id = members.get((house, name))
                if not member_id:
                    continue
                records.append({**speech, "_legislator_id": member_id, "issueID": issue,
                                "nameOfHouse": meeting["nameOfHouse"], "date": meeting["date"],
                                "nameOfMeeting": meeting["nameOfMeeting"]})
        if len(seen) == expected:
            if pending:
                for name, ids in pending.items():
                    for sid in sorted(ids):
                        print(f"::warning::発言者の確認が必要です speechID={sid}", flush=True)
                if unresolved is None:
                    raise InvalidImport(f"Unresolved speakers: {len(pending)}")
                unresolved.update({mid: sorted(pending[name]) for (_, name), mid in members.items()
                                   if name in pending})
                # A partial group would overwrite its complete ordered membership.
                records = [r for r in records if r["_legislator_id"] not in unresolved]
            if len(dedupe_records(records)) != len(records):
                raise InvalidImport("duplicate speech ID")
            return records
        if len(seen) > expected or data.get("nextRecordPosition") != len(seen) + 1:
            raise InvalidImport("incomplete meeting list")


def import_delta(client, legislators, from_date, until, sleep_seconds, dry_run):
    unresolved = {}
    records = fetch_meeting_records(legislators, from_date, until, sleep_seconds, unresolved=unresolved)
    if not records and not unresolved:
        print("stage=verify empty range", flush=True)
        existing = client.get("kokkai_meetings", {
            "select": "id", "and": f"(date.gte.{from_date},date.lte.{until})", "limit": "1",
        })
        if existing:
            raise InvalidImport("no eligible speeches for populated range")
    meetings = {r["issueID"]: r["issueID"] for r in records}
    groups = build_question_groups(records, meetings)
    counts = {m["id"]: [0, 0] for m in legislators}
    for row in records:
        counts[row["_legislator_id"]][0] += 1
    for group in groups:
        counts[group["legislator_id"]][1] += 1
    print(f"range={from_date}..{until} members={len(counts)} meetings={len(meetings)} "
          f"speeches={len(records)} groups={len(groups)} dry_run={dry_run}", flush=True)
    if not dry_run:
        saved = import_records(client, records)
        if saved != (len(meetings), len(records), len(groups)):
            raise InvalidImport("incomplete import")
        now = datetime.now(timezone.utc).isoformat()
        status = [dict(legislator_id=member_id, from_date=from_date, checked_at=now,
                       speech_count=speech_count, group_count=group_count,
                       status="error" if member_id in unresolved else "success",
                       error_message=("Review speechID " + ",".join(unresolved[member_id])
                                      if member_id in unresolved else None), updated_at=now)
                  for member_id, (speech_count, group_count) in counts.items()]
        print("stage=save status batch=1", flush=True)
        try:
            client.post("kokkai_legislator_import_status", status, "legislator_id", resolution="merge-duplicates")
        except Exception:
            print("更新記録で停止。保存の成否は不明です。再送せず照合してください。", flush=True)
            raise
    return {"mode": "delta", "from_date": from_date, "until": until, "dry_run": dry_run,
            "meetings": len(meetings), "speeches_prepared": len(records), "groups_prepared": len(groups),
            "error_count": len(unresolved), "review_speech_ids": sorted({sid for ids in unresolved.values() for sid in ids}),
            "members": [dict(legislator_id=m["id"], name_kanji=m["name_kanji"],
            speech_count=counts[m["id"]][0], group_count=counts[m["id"]][1]) for m in legislators]}


def build_question_groups(records: list[dict[str, Any]], meeting_map: dict[str, str]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in records:
        issue_id = clean(record.get("issueID"))
        meeting_id = meeting_map.get(issue_id)
        speaker = clean(record.get("speaker"))
        if not meeting_id or not speaker:
            continue
        key = (record["_legislator_id"], meeting_id, speaker)
        group = grouped.setdefault(
            key,
            {
                "legislator_id": record["_legislator_id"],
                "meeting_id": meeting_id,
                "speaker": speaker,
                "speeches": [],
                "source_issue_ids": [],
                "orders": [],
            },
        )
        speech_id = clean(record.get("speechID"))
        order = record.get("speechOrder")
        speech_order = int(order) if str(order or "").isdigit() else None
        group["speeches"].append((speech_order, speech_id))
        if issue_id and issue_id not in group["source_issue_ids"]:
            group["source_issue_ids"].append(issue_id)
        if speech_order is not None:
            group["orders"].append(speech_order)

    groups = []
    for group in grouped.values():
        speeches = sorted(group["speeches"], key=lambda row: (row[0] is None, row[0] or 0, row[1]))
        orders = group["orders"]
        groups.append(
            {
                "legislator_id": group["legislator_id"],
                "meeting_id": group["meeting_id"],
                "speaker": group["speaker"],
                "speech_count": len(speeches),
                "source_issue_ids": group["source_issue_ids"],
                "source_speech_ids": [speech_id for _, speech_id in speeches if speech_id],
                "first_speech_order": min(orders) if orders else None,
                "last_speech_order": max(orders) if orders else None,
            }
        )
    return groups


def import_records(client: SupabaseRest, records: list[dict[str, Any]]) -> tuple[int, int, int]:
    records = dedupe_records(records)
    meetings_by_issue: dict[str, dict[str, Any]] = {}
    for record in records:
        issue_id = clean(record.get("issueID"))
        if issue_id:
            meetings_by_issue[issue_id] = {
                "source_issue_id": issue_id,
                "name_of_house": clean(record.get("nameOfHouse")) or None,
                "name_of_meeting": clean(record.get("nameOfMeeting")),
                "meeting_topic": meeting_topic(clean(record.get("nameOfMeeting"))),
                "date": clean(record.get("date")),
            }

    # Use source IDs until PostgreSQL resolves the UUID inside the transaction.
    bundles = {key: {"meeting": row, "speeches": [], "groups": []}
               for key, row in meetings_by_issue.items()}
    groups = build_question_groups(records, {key: key for key in bundles})
    for group in groups:
        bundles[group.pop("meeting_id")]["groups"].append(group)
    for record in records:
        issue_id = clean(record.get("issueID"))
        speech_id = clean(record.get("speechID"))
        if issue_id not in bundles or not speech_id or not clean(record.get("speaker")):
            raise InvalidImport("incomplete meeting")
        order = record.get("speechOrder")
        bundles[issue_id]["speeches"].append(
            {
                "legislator_id": record["_legislator_id"],
                "source_speech_id": speech_id,
                "source_issue_id": issue_id,
                "speech_order": int(order) if str(order or "").isdigit() else None,
                "speaker": clean(record.get("speaker")),
                "speaker_position": None,
                "speech": clean(record.get("speech")),
            }
        )
    for issue_id, bundle in bundles.items():
        safe_id = issue_id if re.fullmatch(r"[A-Za-z0-9_-]+", issue_id) else "invalid"
        print(f"issue={safe_id}", flush=True)
        try:
            client.save_changed("meeting_bundle", [bundle])
        except Exception:
            print(f"会議 {safe_id} で停止。保存の成否は不明です。再送せず照合してください。", flush=True)
            raise
    return len(bundles), len(records), len(groups)


def dedupe_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for record in records:
        speech_id = clean(record.get("speechID"))
        if speech_id and speech_id in seen:
            continue
        if speech_id:
            seen.add(speech_id)
        deduped.append(record)
    return deduped


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import Kokkai question candidates.")
    parser.add_argument("--mode", choices=("delta",), default="delta")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--from-date")
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK)
    parser.add_argument("--sleep", type=float, default=5)
    parser.add_argument("--dry-run", action="store_true", help="Read without database writes")
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.limit < 0 or (args.limit and not args.dry_run):
        raise InvalidImport("partial delta requires dry run")
    if not args.dry_run and args.lookback_days < DEFAULT_LOOKBACK:
        raise InvalidImport("short lookback requires dry run")
    print("stage=configuration", flush=True)
    load_dotenv()
    client = SupabaseRest()
    today = datetime.now(JST).date()
    start = latest_import_from_date(client, args.lookback_days, today)
    if args.from_date:
        requested = parse_date(args.from_date)
        allowed = (latest_import_from_date(client, DEFAULT_LOOKBACK, today)
                   if args.lookback_days < DEFAULT_LOOKBACK else start)
        if requested > parse_date(allowed):
            if not args.dry_run:
                raise InvalidImport("cannot skip unprocessed dates")
            print(f"::warning::試算のみ。指定した開始日では書き込めません。"
                  f"未処理分を含めるには {allowed} 以前を指定してください。", flush=True)
        start = requested.isoformat()
    print("stage=roster", flush=True)
    legislators = active_legislators(client, args.limit or None)
    report = import_delta(client, legislators, start, today.isoformat(), args.sleep, args.dry_run)
    print("stage=report", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if report.get("error_count"):
        print("::error::発言者の確認待ちがあります。該当者は次回も同じ期間を再取得します。")
        return 2
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"::error::Kokkai import stopped: {failure_kind(exc)}", flush=True)
        raise SystemExit(1) from None
