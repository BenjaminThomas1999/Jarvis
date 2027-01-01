"""Normalise only training metrics. Raw tracks never enter the notebook."""

import asyncio
import re
import statistics
from datetime import date, timedelta
from pathlib import Path

from settings import MEMORY


def pace(seconds):
    minutes, sec = divmod(round(seconds), 60)
    return f"{minutes}:{sec:02}"


def run(day, km, seconds, hr=None, load=None):
    return {
        "day": day,
        "km": round(km, 2),
        "pace": pace(seconds / km),
        "bpm": hr or "-",
        "load": load or "-",
    }


def fit_runs(folder):
    import fitdecode

    rows = []
    for path in Path(folder).expanduser().rglob("*"):
        if path.suffix.lower() != ".fit":
            continue
        with fitdecode.FitReader(path) as reader:
            for f in reader:
                if not isinstance(f, fitdecode.FitDataMessage) or f.name != "session":
                    continue
                d = {field.name: field.value for field in f.fields}
                if (
                    d.get("sport") != "running"
                    or not d.get("total_distance")
                    or not d.get("total_timer_time")
                ):
                    continue
                day = d["start_time"].astimezone().date().isoformat()
                rows.append(
                    run(
                        day,
                        d["total_distance"] / 1000,
                        d["total_timer_time"],
                        d.get("avg_heart_rate"),
                    )
                )
    return rows


def field(text, key, pattern):
    match = re.search(r"(?i)(?:" + key + r')["\s:=]*(' + pattern + r")", text)
    return match[1] if match else ""


def records(text):
    for block in re.split(r"(?m)^\s*\d+[.)]\s+", text)[1:]:
        if not block.strip():
            continue
        if not re.search(
            r"(?i)\b(run|running|trail run|treadmill|indoor run|track run)\b|sport\(10[0-3]\)",
            block.splitlines()[0],
        ):
            continue
        day = re.search(r"\d{4}-\d\d-\d\d", block)
        if day:
            yield day[0], block


def parse(day, text):
    km = field(text, "distance", r"[\d.]+(?=\s*km)")
    duration = field(text, "duration|workout time", r"\d+(?::\d+){1,2}")
    if not km or not float(km) or not duration:
        return
    seconds = sum(int(n) * 60**i for i, n in enumerate(reversed(duration.split(":"))))
    return run(
        day,
        float(km),
        seconds,
        field(text, "average heart rate|avg hr", r"\d{2,3}"),
        field(text, "training load", r"\d+"),
    )


async def download(days, existing):
    from .coros_auth import connect

    rows = []
    warnings = []
    async with connect() as (call, names):
        today = date.today()
        details = 0
        for offset in range(0, days, 31):
            end = today - timedelta(days=offset)
            start = today - timedelta(days=min(days, offset + 31) - 1)
            text = await call(
                "querySportRecords",
                startDate=start.strftime("%Y%m%d"),
                endDate=end.strftime("%Y%m%d"),
                limit=100,
            )
            if (
                not text
                or (not list(records(text)) and "0 records" not in text)
                or len(list(records(text))) >= 100
            ):
                warnings.append(str(start))
            for day, block in records(text):
                label = field(block, "labelId", r"[\w-]+")
                sport = field(block, "sportType", r"\d+")
                item = parse(day, block)
                if not item:
                    warnings.append(day)
                    continue
                if (
                    label
                    and "queryActivitySummary" in names
                    and sport
                    and item["bpm"] == "-"
                    and details < 10
                    and not any(
                        r["day"] == day
                        and r["km"] == item["km"]
                        and r.get("bpm", "-") != "-"
                        for r in existing
                    )
                ):
                    block += "\n" + await call(
                        "queryActivitySummary", labelId=label, sportType=int(sport)
                    )
                    details += 1
                rows.append(parse(day, block))
        if "queryEvoLab" in names:
            for params in ({}, {"section": "trainingLoad", "days": 7}):
                text = await call("queryEvoLab", **params)
                for line in text.splitlines():
                    match = re.fullmatch(
                        r"(?i)\s*[-* ]*(VO2 max|VO₂ max|running (?:level|fitness)|threshold (?:pace|heart rate)|(?:short.term |long.term |weekly )?(?:training )?load(?: ratio)?)\s*[:=]\s*([\d.: /%a-z-]{1,30})",
                        line,
                    )
                    if match:
                        rows.append(
                            dict(day=str(today), metric=match[1], value=match[2])
                        )
    return rows, warnings


def saved(text):
    out = []
    for line in text.splitlines():
        if not line.startswith("| 20"):
            continue
        day, km, speed, hr, load, metric, value = line.strip("|").split(" | ")
        if metric != "-":
            out.append(dict(day=day.strip(), metric=metric, value=value.strip()))
        else:
            out.append(
                dict(day=day.strip(), km=float(km), pace=speed, bpm=hr, load=load)
            )
    return out


def merge(old, new):
    result = {}
    for row in old + new:
        key = (row["day"], row.get("metric"), row.get("km"), row.get("pace"))
        result[key] = {
            **result.get(key, {}),
            **{k: v for k, v in row.items() if v != "-"},
        }
    return sorted(result.values(), key=lambda r: r["day"], reverse=True)


def training_log(text, rows):
    lines = [
        "# Running and fitness",
        "",
        "| Date | km | min/km | bpm | Load | Metric | Value |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in merge(saved(text), rows):
        lines.append(
            "| "
            + " | ".join(
                str(row.get(k, "-"))
                for k in ("day", "km", "pace", "bpm", "load", "metric", "value")
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def report(rows, days):
    today = date.today()
    runs = [
        r
        for r in rows
        if "km" in r and 0 <= (today - date.fromisoformat(r["day"])).days < days
    ]
    periods = []
    for offset in range(0, days, 28):
        group = [
            r
            for r in runs
            if offset <= (today - date.fromisoformat(r["day"])).days < offset + 28
        ]
        bands = {}
        for r in group:
            if r.get("bpm", "-") == "-":
                continue
            m, s = map(int, r["pace"].split(":"))
            bands.setdefault(int(r["bpm"]) // 5 * 5, []).append(m * 60 + s)
        periods.append(
            dict(
                days_ago=offset,
                window_days=min(28, days - offset),
                active_days=len({r["day"] for r in group}),
                count=len(group),
                km=round(sum(r["km"] for r in group), 1),
                median_pace_by_5bpm_band={
                    k: [pace(statistics.median(v)), len(v)] for k, v in bands.items()
                },
            )
        )
    return dict(
        recent=runs[:12],
        fitness=[r for r in rows if "metric" in r][:15],
        periods=periods,
    )


def coros(days=365):
    days = max(1, min(days, 365))
    file = MEMORY / "Jarvis/training.md"
    old = saved(file.read_text()) if file.is_file() else []
    rows = []
    status = "Saved data only. Run jarvis --coros-login or import FIT files."
    if (Path.home() / ".config/jarvis/coros/tokens").exists():
        try:
            rows, warnings = asyncio.run(asyncio.wait_for(download(days, old), 90))
            status = f"Parsed {len(rows)} records. History may be partial. Check windows: {warnings}"
        except Exception as exc:
            status = f"Refresh failed ({type(exc).__name__}). Using saved data."
    return dict(status=status, _save=rows, **report(merge(old, rows), days))
