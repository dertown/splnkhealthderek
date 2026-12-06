#!/usr/bin/env python3
"""Generate Dashboard Studio XML views. Run from the repo root."""
from __future__ import annotations

import csv
import json
import re
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[1]
VIEWS = ROOT / "default" / "data" / "ui" / "views"

# Palette follows the reference "mapping" screen: navy canvas, dark bordered cards,
# blue KPI numbers and links, muted table headers, tinted status pills.
GREEN = "#3FB950"
YELLOW = "#E3B341"
RED = "#F85149"
BLUE = "#58A6FF"
MUTED = "#8B949E"
# Button looks from the reference screen: solid blue (dark label), solid green
# (white label), and a dark outlined secondary button (light label).
BTN_BLUE = BLUE
BTN_GREEN = "#2EA043"
BTN_SECONDARY = "#1B2438"
BUTTON_STYLES = {
    BTN_BLUE: {"ink": "#0B1220", "stroke": None},
    BTN_GREEN: {"ink": "#FFFFFF", "stroke": None},
    BTN_SECONDARY: {"ink": "#E6EDF3", "stroke": "#34405A"},
}
ACCENT = [BLUE, "#3FB950", "#E3B341", "#F85149", "#A371F7"]

HEALTH_COLORS = [
    {"value": RED, "to": 0.5},
    {"value": YELLOW, "from": 0.5, "to": 1.5},
    {"value": GREEN, "from": 1.5},
]

# Map the status word itself to that word's color (GREEN is green, RED is red).
STATUS_COLORS = [
    {"match": "GREEN", "value": GREEN},
    {"match": "YELLOW", "value": YELLOW},
    {"match": "RED", "value": RED},
    {"match": "N/A", "value": YELLOW},
    {"match": "LOCAL", "value": GREEN},
    {"match": "READY", "value": GREEN},
    {"match": "PROVIDER", "value": GREEN},
    {"match": "FAILED", "value": RED},
    {"match": "MISCONFIG", "value": RED},
    {"match": "WAITING", "value": YELLOW},
    {"match": "STALLED", "value": RED},
    {"match": "REPLIED", "value": GREEN},
    {"match": "IDLE", "value": "#6B6B6B"},
    {"match": "WAIT", "value": "#6B6B6B"},
    {"match": "PASS", "value": GREEN},
    {"match": "TESTING", "value": YELLOW},
    {"match": "SKIP", "value": "#6B6B6B"},
    {"match": "FAIL", "value": RED},
]

# Row colors: 1=red/alert, 2=yellow, 3=green/ok
ROW_COLORS = [
    {"from": 0, "to": 1.5, "value": "#2A1519"},
    {"from": 1.5, "to": 2.5, "value": "#262011"},
    {"from": 2.5, "to": 4, "value": "#151D2F"},
]

# Status words render as tinted pills: bright text on a dark tint of the same hue.
_PILL_WORDS = {
    "red": ["RED", "ALERT", "HOST DOWN", "DATA SILENT", "HEARTBEAT ONLY", "HIGH", "CLOCK AHEAD", "FAILED", "failed", "FAIL", "MISCONFIG", "STALLED"],
    "amber": ["YELLOW", "DELAYED", "WARMUP", "WATCH", "N/A", "open", "TESTING", "WAITING", "RECURRING"],
    "green": ["GREEN", "OK", "approved", "replied", "PASS", "LOCAL", "READY", "PROVIDER", "Approve"],
    "grey": ["dismissed", "IDLE", "SKIP", "WAIT", "Dismiss"],
}
_PILL_INK = {"red": RED, "amber": YELLOW, "green": GREEN, "grey": MUTED}
_PILL_TINT = {"red": "#3D1418", "amber": "#3A2E0C", "green": "#0F2D1A", "grey": "#222B3A"}
PILL_TEXT = [{"match": w, "value": _PILL_INK[k]} for k, ws in _PILL_WORDS.items() for w in ws]
PILL_BG = [{"match": w, "value": _PILL_TINT[k]} for k, ws in _PILL_WORDS.items() for w in ws]
PILL_COLUMNS = ["severity", "status", "state", "baseline_state", "latency_state", "hec_state", "tile_status", "decision", "recurring", "approve", "dismiss"]


def model_dropdown_items() -> list[dict]:
    """Static Model dropdown entries so Studio always renders a list of names."""
    prov_labels: dict[str, str] = {}
    with (ROOT / "lookups" / "dq_agent_ai_providers.csv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            prov_labels[(row.get("provider") or "").strip()] = (row.get("provider_label") or row.get("provider") or "").strip()
    items: list[dict] = []
    seen: set[str] = set()
    with (ROOT / "lookups" / "dq_agent_ai_models.csv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            provider = (row.get("provider") or "none").strip()
            model = (row.get("model") or "none").strip()
            name = (row.get("model_label") or model).strip()
            if provider == "none" or model == "none":
                if "none" not in seen:
                    seen.add("none")
                    items.append({"label": "None — local briefing only", "value": "none"})
                continue
            key = f"{provider}|{model}"
            if key in seen:
                continue
            seen.add(key)
            pl = prov_labels.get(provider, provider)
            items.append({"label": f"{name} ({pl})", "value": model})
    return items


def wrap(label: str, description: str, definition: dict) -> str:
    body = json.dumps(definition, indent=2)
    return (
        f'<dashboard version="2" theme="dark">\n'
        f"  <label>{xml_escape(label)}</label>\n"
        f"  <description>{xml_escape(description)}</description>\n"
        f"  <definition><![CDATA[\n{body}\n]]></definition>\n"
        f"</dashboard>\n"
    )


def ds(name: str, query: str, earliest: str | None = None, latest: str | None = None, refresh: str | None = "5m") -> dict:
    options: dict = {"query": query.strip()}
    if refresh:
        options["refresh"] = refresh
        options["refreshType"] = "delay"
    if earliest is not None or latest is not None:
        options["queryParameters"] = {
            "earliest": earliest if earliest is not None else "$global_time.earliest$",
            "latest": latest if latest is not None else "$global_time.latest$",
        }
    return {"type": "ds.search", "name": name, "options": options}


def chain(name: str, parent: str, query: str) -> dict:
    return {
        "type": "ds.chain",
        "name": name,
        "options": {"extend": parent, "query": query.strip()},
    }


def timerange(default: str = "-24h@h,now") -> dict:
    return {
        "type": "input.timerange",
        "title": "Time range",
        "options": {"token": "global_time", "defaultValue": default},
    }


def defaults() -> dict:
    return {
        "dataSources": {
            "ds.search": {
                "options": {
                    "queryParameters": {
                        "earliest": "$global_time.earliest$",
                        "latest": "$global_time.latest$",
                    }
                }
            }
        }
    }


def md(text: str, font: str = "default") -> dict:
    return {
        "type": "splunk.markdown",
        "options": {"markdown": text, "fontSize": font, "backgroundColor": "transparent"},
    }


def decision_button(title: str, ds_id: str, token: str = "tok_action", fill: str | None = None) -> dict:
    """One-row table so row._click_action.value is a real table drilldown.

    The action lives in a hidden _ field so the label is the only visible column and
    fills the table; a second visible column forces Studio scrollbars in the pill.
    Hidden _pressed (0/1) flips the button to its negative: fill with its ink label,
    then the ink color with a fill-colored label once clicked. Studio has no hover state.
    """
    viz = table(title, ds_id, count=1)
    viz["showLastUpdated"] = False
    viz["showProgressBar"] = False
    viz["eventHandlers"] = [
        {
            "type": "drilldown.setToken",
            "options": {
                "tokens": [{"token": token, "key": "row._click_action.value"}],
            },
        }
    ]
    viz["options"]["headerVisibility"] = "none"
    viz["options"]["fontSize"] = "default"
    viz["options"]["columnFormat"] = {"button_label": {"align": "center"}}
    if fill:
        ink = BUTTON_STYLES.get(fill, {}).get("ink", BUTTON_INK)
        viz["options"]["backgroundColor"] = fill
        viz["options"]["tableFormat"] = {
            "rowBackgroundColors": "> table | seriesByName(\"_pressed\") | rangeValue(btnFill)",
            "rowColors": "> table | seriesByName(\"_pressed\") | rangeValue(btnText)",
            "headerBackgroundColor": fill,
            "headerColor": ink,
            "align": "center",
        }
        viz["context"] = {
            "btnFill": [{"value": fill, "to": 0.5}, {"value": ink, "from": 0.5}],
            "btnText": [{"value": ink, "to": 0.5}, {"value": fill, "from": 0.5}],
        }
    return viz


def single_status(title: str, ds_id: str, value_field: str, score_field: str) -> dict:
    return {
        "type": "splunk.singlevalue",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            "majorValue": f"> primary | seriesByName(\"{value_field}\") | lastPoint()",
            "majorColor": f"> primary | seriesByName(\"{value_field}\") | lastPoint() | matchValue(statusColors)",
            "backgroundColor": "transparent",
            "majorFontSize": 36,
        },
        "context": {"statusColors": STATUS_COLORS},
    }


def single_number(title: str, ds_id: str, field: str, unit: str = "", spark: str | None = None, precision: int = 1) -> dict:
    options = {
        "majorValue": f"> primary | seriesByName(\"{field}\") | lastPoint()",
        "backgroundColor": "transparent",
        "shouldUseThousandSeparators": True,
        "numberPrecision": precision,
        "majorFontSize": 32,
        "majorColor": BLUE,
    }
    if unit:
        options["unit"] = unit
        options["unitPosition"] = "after"
    if spark:
        options["sparklineValues"] = f"> primary | seriesByName(\"{spark}\")"
        options["sparklineDisplay"] = "below"
        options["showSparklineAreaGraph"] = True
        options["trendDisplay"] = "percent"
        options["trendValue"] = "> sparklineValues | delta(-2)"
    else:
        options["sparklineDisplay"] = "off"
        options["trendDisplay"] = "off"
    return {
        "type": "splunk.singlevalue",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": options,
    }


def table(title: str, ds_id: str, rank_field: str = "_color_rank", count: int = 20) -> dict:
    return {
        "type": "splunk.table",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            "count": count,
            "showRowNumbers": False,
            "showInternalFields": False,
            "tableFormat": {
                "rowBackgroundColors": f"> table | seriesByName(\"{rank_field}\") | rangeValue(rowColors)",
                "headerBackgroundColor": "transparent",
                "headerColor": MUTED,
            },
            "columnFormat": {
                col: {
                    "rowColors": f"> table | seriesByName(\"{col}\") | matchValue(pillText)",
                    "rowBackgroundColors": f"> table | seriesByName(\"{col}\") | matchValue(pillBg)",
                }
                for col in PILL_COLUMNS
            },
        },
        "context": {"rowColors": ROW_COLORS, "pillText": PILL_TEXT, "pillBg": PILL_BG},
        "eventHandlers": [
            {
                "type": "drilldown.linkToSearch",
                "options": {
                    "type": "auto",
                    "newTab": True,
                },
            }
        ],
    }


def column_formats(viz: dict, formats: dict) -> None:
    """Add width and alignment without losing a column's status pill colors."""
    columns = viz["options"]["columnFormat"]
    for col, fmt in formats.items():
        columns[col] = columns.get(col, {}) | fmt


def open_dashboard(viz: dict, dashboard: str) -> dict:
    """Clicking the panel opens another dashboard in this app."""
    viz["eventHandlers"] = [
        {
            "type": "drilldown.linkToDashboard",
            "options": {"app": "splunk_exec_health", "dashboard": dashboard, "newTab": False},
        }
    ]
    return viz


def drill_source(viz: dict, field: str = "data_source") -> dict:
    """Click a topology row or node to set tok_data_source (does not open Search)."""
    viz = dict(viz)
    viz["eventHandlers"] = [
        {
            "type": "drilldown.setToken",
            "options": {
                "tokens": [{"token": "tok_data_source", "key": f"row.{field}.value"}],
            },
        }
    ]
    return viz


def line(title: str, ds_id: str, y_title: str) -> dict:
    return {
        "type": "splunk.line",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            "seriesColors": ACCENT,
            "legendDisplay": "right",
            "yAxisTitleText": y_title,
            "nullValueDisplay": "connect",
            "lineWidth": 2,
            "markerDisplay": "off",
        },
    }


def area(title: str, ds_id: str, y_title: str) -> dict:
    return {
        "type": "splunk.area",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            "seriesColors": ACCENT,
            "legendDisplay": "right",
            "yAxisTitleText": y_title,
            "areaOpacity": 0.35,
            "nullValueDisplay": "connect",
        },
    }


def pie(title: str, ds_id: str) -> dict:
    return {
        "type": "splunk.pie",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            "seriesColors": ACCENT + ["#00CDAF", "#DD9900", "#FF677B", "#009CEB", "#7B56DB"],
            "legendDisplay": "right",
            "labelDisplay": "valuesAndPercentage",
            "showDonutHole": True,
            "collapseThreshold": 0.03,
            "collapseLabel": "other",
        },
    }


def block(item: str, x: int, y: int, w: int, h: int) -> dict:
    return {"item": item, "type": "block", "position": {"x": x, "y": y, "w": w, "h": h}}


def input_block(item: str, x: int, y: int, w: int, h: int) -> dict:
    return {"item": item, "type": "input", "position": {"x": x, "y": y, "w": w, "h": h}}


def linkgraph(title: str, ds_id: str, field_order: list[str]) -> dict:
    return {
        "type": "splunk.linkgraph",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            # Must be a JSON array. A comma-separated string makes Dashboard Studio
            # throw "f.forEach is not a function" because getField() is an array.
            "fieldOrder": field_order,
            "linkColor": BLUE,
            "nodeHighlightColor": "#A371F7",
            "nodeWidth": 170,
            "nodeHeight": 22,
            "nodeSpacingX": 40,
            "nodeSpacingY": 12,
            "resultLimit": 40,
            "showNodeCounts": True,
            "showValueCounts": True,
        },
    }


def sankey(title: str, ds_id: str) -> dict:
    return {
        "type": "splunk.sankey",
        "title": title,
        "dataSources": {"primary": ds_id},
        "showLastUpdated": True,
        "showProgressBar": True,
        "options": {
            "colorMode": "categorical",
            "linkOpacity": 0.6,
            "seriesColors": ACCENT,
        },
    }


def grid(structure: list, extra_inputs: list | None = None, include_time: bool = True) -> dict:
    inputs = (["input_global_trp"] if include_time else []) + (extra_inputs or [])
    layout: dict = {"type": "grid", "structure": structure}
    if inputs:
        layout["globalInputs"] = inputs
    return layout


# ---------------------------------------------------------------------------
# Dashboard Studio card styling
#
# Every view is written as a grid of blocks. studio_cards() turns that grid into a
# Dashboard Studio absolute layout shaped like the reference screen: a navy canvas,
# dark KPI cards across the top, and everything else flat and edge to edge, each
# section opened by a hairline rule and a small muted caption. Panels keep their ids and data.
# ---------------------------------------------------------------------------

CANVAS = "#151D2F"
CARD_FILL = "#0C121F"
CARD_LINE = "#222C41"
HEADER_FILL = "#0C121F"
# Tables sit flat on the page like the reference screen: same fill as the canvas.
TABLE_FILL = CANVAS
ACCENT_BARS = False
ACCENT_KPI = BLUE
ACCENT_TABLE = BLUE
ACCENT_CHART = BLUE
ACCENT_GRAPH = BLUE
CANVAS_W = 1200
GUTTER = 6
FLAT_PAD = 12
CAP_H = 24
SECTION_TYPES = ("splunk.table", "splunk.line", "splunk.area", "splunk.column", "splunk.pie", "splunk.linkgraph", "splunk.sankey")
BAR_H = 4
# Buttons render as a compact rounded pill centered in their grid cell. The table
# inside shows a single auto-width column; a fixed-width or second column makes
# Studio add scrollbars that hide the label.
BUTTON_W = 200
BUTTON_H = 52
BUTTON_RX = 6
BUTTON_PAD_X = 8
BUTTON_PAD_Y = 4
BUTTON_INK = "#000000"
HIDDEN_PREFIXES = ()
TRANSPARENT_TYPES = (
    "splunk.table", "splunk.line", "splunk.area", "splunk.column", "splunk.pie", "splunk.linkgraph", "splunk.sankey",
    "splunk.singlevalue", "splunk.markdown",
)


def _rect(fill: str, stroke: str | None = None, rx: int = 8) -> dict:
    options: dict = {"fillColor": fill, "rx": rx}
    if stroke:
        options["strokeColor"] = stroke
        options["strokeWidth"] = 1
    return {"type": "splunk.rectangle", "options": options}


def _accent_for(viz: dict) -> str | None:
    if not ACCENT_BARS:
        return None
    vtype = viz.get("type", "")
    if vtype == "splunk.singlevalue":
        return ACCENT_KPI
    if vtype == "splunk.table":
        return ACCENT_TABLE
    if vtype in ("splunk.linkgraph", "splunk.sankey"):
        return ACCENT_GRAPH
    if vtype in ("splunk.line", "splunk.area", "splunk.column"):
        return ACCENT_CHART
    return None


def _is_button(viz: dict) -> bool:
    return viz.get("type") == "splunk.table" and viz.get("options", {}).get("headerVisibility") == "none"


def full_width_tables(structure: list, vizzes: dict) -> list:
    """Give every table its own full-width row.

    Whatever shared a row with a table stretches to fill the row it keeps, and the
    rows below move down to make room. Buttons stay where they are.
    """
    rows: dict[int, list] = {}
    for block_def in structure:
        rows.setdefault(block_def["position"]["y"], []).append(block_def)
    placed: list = []
    shift = 0
    for y in sorted(rows):
        members = sorted(rows[y], key=lambda b: b["position"]["x"])
        tables = [
            b for b in members
            if b.get("type") != "input"
            and vizzes[b["item"]].get("type") == "splunk.table"
            and not _is_button(vizzes[b["item"]])
        ]
        if not tables or all(b["position"]["w"] >= CANVAS_W for b in tables):
            for b in members:
                placed.append(b | {"position": b["position"] | {"y": y + shift}})
            continue
        top = y + shift
        others = [b for b in members if b not in tables]
        if others:
            used = sum(b["position"]["w"] for b in others)
            x = 0
            for i, b in enumerate(others):
                w = CANVAS_W - x if i == len(others) - 1 else b["position"]["w"] * CANVAS_W // used
                placed.append(b | {"position": b["position"] | {"x": x, "y": top, "w": w}})
                x += w
            top += max(b["position"]["h"] for b in others)
        for b in tables:
            placed.append(b | {"position": b["position"] | {"x": 0, "y": top, "w": CANVAS_W}})
            top += b["position"]["h"]
        shift = top - y - max(b["position"]["h"] for b in members)
    return placed


def studio_cards(definition: dict) -> dict:
    layout = definition.get("layout", {})
    if layout.get("type") != "grid":
        return definition
    vizzes = definition.setdefault("visualizations", {})
    layout["structure"] = full_width_tables(layout.get("structure", []), vizzes)
    for viz in vizzes.values():
        if viz.get("type") in TRANSPARENT_TYPES:
            viz.setdefault("options", {}).setdefault("backgroundColor", "transparent")
        if "showLastUpdated" in viz:
            viz["showLastUpdated"] = False

    structure: list = []
    bottom = 0
    n = 0
    for block_def in layout.get("structure", []):
        item = block_def["item"]
        pos = block_def["position"]
        x, y, w, h = pos["x"], pos["y"], pos["w"], pos["h"]
        bottom = max(bottom, y + h)
        if block_def.get("type") == "input":
            structure.append(block(item, x + GUTTER, y + GUTTER, w - 2 * GUTTER, h - GUTTER) | {"type": "input"})
            continue
        viz = vizzes[item]
        if _is_button(viz):
            n += 1
            bw = min(BUTTON_W, w - 2 * GUTTER)
            bx = x + (w - bw) // 2
            by = y + (h - BUTTON_H) // 2
            pill_id = f"pill_{n}"
            pill_fill = viz["options"].get("backgroundColor", ACCENT_TABLE)
            vizzes[pill_id] = _rect(pill_fill, BUTTON_STYLES.get(pill_fill, {}).get("stroke"), rx=BUTTON_RX)
            structure.append(block(pill_id, bx, by, bw, BUTTON_H))
            structure.append(block(
                item, bx + BUTTON_PAD_X, by + BUTTON_PAD_Y, bw - 2 * BUTTON_PAD_X, BUTTON_H - 2 * BUTTON_PAD_Y,
            ))
            continue
        if item.startswith(HIDDEN_PREFIXES) or viz.get("hideWhenNoData"):
            structure.append(block(item, x + GUTTER, y + GUTTER, w - 2 * GUTTER, h - 2 * GUTTER))
            continue
        n += 1
        if viz.get("type") == "splunk.singlevalue":
            # KPI tiles are the only cards, like the summary tiles in the reference screen.
            card_id = f"card_{n}"
            vizzes[card_id] = _rect(CARD_FILL, CARD_LINE)
            structure.append(block(card_id, x + GUTTER, y + GUTTER, w - 2 * GUTTER, h - 2 * GUTTER))
            structure.append(block(item, x + 14, y + 14, w - 28, h - 26))
            continue
        # Everything else sits flat on the page: a hairline rule, a small muted caption
        # in place of the panel title, then the table or chart edge to edge.
        fx, fw = x + FLAT_PAD, w - 2 * FLAT_PAD
        top = y + GUTTER
        if viz.get("type") in SECTION_TYPES:
            rule_id = f"rule_{n}"
            vizzes[rule_id] = _rect(CARD_LINE, None, rx=0)
            structure.append(block(rule_id, fx, top, fw, 1))
            title = viz.pop("title", None)
            if title:
                cap_id = f"cap_{n}"
                vizzes[cap_id] = {
                    "type": "splunk.markdown",
                    "options": {"markdown": title, "fontSize": "small", "fontColor": MUTED, "backgroundColor": "transparent"},
                }
                structure.append(block(cap_id, fx, top + 4, fw, CAP_H))
                top += CAP_H + 4
        structure.append(block(item, fx, top, fw, max(40, y + h - GUTTER - top)))

    new_layout: dict = {
        "type": "absolute",
        "options": {"width": CANVAS_W, "height": bottom + GUTTER * 2, "display": "fit-to-width", "backgroundColor": CANVAS},
        "structure": structure,
    }
    if layout.get("globalInputs"):
        new_layout["globalInputs"] = layout["globalInputs"]
    definition["layout"] = new_layout
    return definition


# ---------------------------------------------------------------------------
# Executive Overview
# ---------------------------------------------------------------------------

# Worst current color per health-report feature across every instance.
Q_HEALTH_BY_FEATURE = r"""
search `exec_health_health_report`
| eval health_val=lower(coalesce(color, "unknown"))
| stats latest(health_val) as health_val by host, feature
| eval score=case(health_val="green", 2, health_val="yellow", 1, health_val="red", 0, 1=1, 1)
| stats min(score) as score, count(eval(score<2)) as unhealthy_hosts by feature
""".strip()

# Complete days only (the data source ends at @d): a partial "today" would always
# look like a large drop against the 7-day average.
Q_LICENSE_DAILY = r"""
search `exec_health_license_usage`
| bin _time span=1d
| stats sum(b) as bytes by _time
| eval daily_GB=bytes/1024/1024/1024
| streamstats window=7 current=f avg(daily_GB) as ma_7d
| eval ma_7d=round(ma_7d, 3), daily_GB=round(daily_GB, 3)
| eval variance_pct=if(ma_7d>0, round(((daily_GB-ma_7d)/ma_7d)*100, 1), 0)
| eval health_score=case(isnull(ma_7d), 2, daily_GB < ma_7d*(1-`exec_health_drop_red_pct`/100), 0, daily_GB < ma_7d*(1-`exec_health_drop_yellow_pct`/100), 1, 1=1, 2)
| eval health_label=case(health_score=0, "RED", health_score=1, "YELLOW", 1=1, "GREEN")
| sort _time
""".strip()

Q_INDEXER_CLUSTER = (
    Q_HEALTH_BY_FEATURE
    + "\n"
    + r"""| stats min(score) as health_score, count as features, count(eval(score<2)) as unhealthy
| where features>0
| eval clustering_status=case(health_score>=2, "GREEN", health_score>=1, "YELLOW", 1=1, "RED")
| eval status_detail=unhealthy." / ".features." features not green"
| appendpipe [
    stats count
    | where count=0
    | eval clustering_status="N/A", health_score=1, status_detail="No health.log events"
]
""".strip()
)

# Hostwide fields are nested JSON (data.cpu_user_pct, data.mem_used in MB).
Q_SHC = r"""
search index=_introspection sourcetype=splunk_resource_usage component=Hostwide
| eval cpu_pct=coalesce('data.cpu_system_pct', 0)+coalesce('data.cpu_user_pct', 0)
| stats avg(cpu_pct) as avg_cpu, dc(host) as hosts
| where hosts>0
| eval avg_cpu=round(avg_cpu, 1)
| eval health_score=case(avg_cpu>=90, 0, avg_cpu>=75, 1, 1=1, 2)
| eval shc_status=case(health_score=2, "GREEN", health_score=1, "YELLOW", 1=1, "RED")
| eval status_detail=avg_cpu."% CPU across ".hosts." host(s)"
| appendpipe [
    stats count
    | where count=0
    | eval shc_status="N/A", health_score=1, status_detail="No _introspection data"
]
""".strip()

Q_LIVE = r"""
| tstats count as events where index=`exec_health_idx` earliest=-15m latest=now
| appendpipe [ stats count | where count=0 | eval events=0 ]
| eval events_per_sec=round(events/900, 1)
""".strip()


def live_by_index(earliest: str, window_sec: int) -> str:
    """Events written to each index in a fixed window, with the rate for that window.

    The total row is a second tstats so a head on the busiest indexes does not
    change the estate total. Hosts and sourcetypes stay blank on that row because
    a sum would count the same host twice.
    """
    return f"""
| tstats count as events, dc(host) as hosts, dc(sourcetype) as sourcetypes, latest(_time) as last_seen where index=`exec_health_idx` earliest={earliest} latest=now by index
| eval events_per_sec=round(events/{window_sec}, 2)
| eval last_event=strftime(last_seen, "%Y-%m-%d %H:%M:%S")
| sort 0 -events
| head 40
| append [
    | tstats count as events where index=`exec_health_idx` earliest={earliest} latest=now
    | appendpipe [ stats count | where count=0 | eval events=0 ]
    | eval index="All indexes", events_per_sec=round(events/{window_sec}, 2)
]
| eval _order=if(index="All indexes", 0, 1)
| sort 0 _order -events
| fields - last_seen _order
| table index, events, events_per_sec, hosts, sourcetypes, last_event
""".strip()


Q_LIVE_BY_INDEX = live_by_index("-15m", 900)
Q_INDEXED_BY_INDEX = live_by_index("-4h", 14400)

Q_TOP_INDEXES = r"""
search `exec_health_license_usage`
| eval GB=round(b/1024/1024/1024, 3)
| stats sum(GB) as GB by idx
| rename idx as index
| sort 0 -GB
| head 10
| table index, GB
""".strip()

Q_INTROSPECTION = r"""
search index=_introspection sourcetype=splunk_resource_usage component=Hostwide
| eval cpu_pct=coalesce('data.cpu_system_pct', 0)+coalesce('data.cpu_user_pct', 0)
| eval mem_used_gb=round(coalesce('data.mem_used', 0)/1024, 2)
| stats avg(cpu_pct) as avg_cpu_pct, max(cpu_pct) as max_cpu_pct, latest(mem_used_gb) as mem_used_gb by host
| eval avg_cpu_pct=round(avg_cpu_pct, 1), max_cpu_pct=round(max_cpu_pct, 1)
| eval _color_rank=case(max_cpu_pct>=90, 1, max_cpu_pct>=75, 2, 1=1, 3)
| sort 0 -max_cpu_pct
""".strip()

def host_baseline_core(host_clause: str = "") -> str:
    """Per-host 15m volume vs the prior 24h (96 buckets) of the same host.

    - timechart + fillnull + untable zero-fills buckets, so a host that drops to 0
      events still produces a row (tstats alone emits nothing for an empty bucket).
    - Only the newest bucket that closed at least 5 minutes ago is scored, so a
      still-filling bucket or normal indexing lag is never read as a drop.
    Shared by the dashboards and savedsearches.conf so the logic cannot drift.
    """
    where_host = f" {host_clause}" if host_clause else ""
    return (
        f"| tstats count as events where index=`exec_health_idx`{where_host} earliest=-25h@m latest=@m by _time span=15m host\n"
        "| timechart span=15m limit=0 useother=f sum(events) as events by host\n"
        "| fillnull value=0\n"
        "| untable _time host events\n"
        "| where _time+900+300 <= now()\n"
        "| streamstats window=96 current=f avg(events) as mean_vol stdev(events) as stdev_vol count as samples by host\n"
        "| eventstats max(_time) as scored_bucket\n"
        "| where _time=scored_bucket\n"
        "| eval sigma=`exec_health_sigma`, mean_vol=round(mean_vol, 1), stdev_vol=round(stdev_vol, 1), lower_bound=round(mean_vol-(sigma*stdev_vol), 1)\n"
        '| eval baseline_state=case(samples<8, "WARMUP", stdev_vol>0 AND events < lower_bound AND mean_vol>10, "ALERT", 1=1, "OK")\n'
        "| eval z_score=if(stdev_vol>0, round((events-mean_vol)/stdev_vol, 2), 0)"
    )


Q_TOPO_ENRICH = r"""
| rex field=source "(?i)(?:^|[^A-Za-z])(?<net_proto>tcp|udp)[:/](?<net_port>\d+)"
| eval net_label=case(
    lower(net_proto)="udp" AND isnotnull(net_port), "UDP:".net_port,
    lower(net_proto)="tcp" AND isnotnull(net_port), "TCP:".net_port,
    1=1, null())
| eval os_class=case(
    match(sourcetype, "(?i)wineventlog|WinHostMon|XmlWinEventLog|^Perfmon|WinRegistry|powershell|^windows:|MSAD:|DhcpSrvLog|^IIS"), "Windows",
    match(source, "(?i)WinEventLog|Perfmon:|\\\\Windows\\\\"), "Windows",
    match(sourcetype, "(?i)^linux_|^osnix|^unix:|^auditd|^journald|^selinux|^secure$|^messages$|^df$|^cpu$|^iostat|^vmstat|^interfaces|^lastlog|^openPorts|^hardware|^netstat|^yum"), "Linux",
    match(source, "(?i)^/var/|^/opt/|^/etc/|^/usr/|^/home/"), "Linux",
    1=1, null())
| eval host_key=if(match(host, "^[0-9.]+$"), host, lower(replace(host, "\..*$", "")))
| append [
    search index=_internal sourcetype=splunkd source=*metrics.log (group=tcpin_connections OR group=udpin_connections)
    | fillnull value="" hostname sourceHost sourceIp
    | eval fwd=lower(trim(coalesce(fwdType, "")))
    | eval conn=lower(trim(coalesce(connectionType, "")))
    | eval forwarder_class=if(group="tcpin_connections", case(
        match(fwd, "^(uf|lwf)$"), "UF",
        match(fwd, "^(full|hf|hwf)$"), "HF",
        1=1, null()), null())
    | eval conn_os=case(match(lower(coalesce(os, "")), "linux"), "Linux", match(lower(coalesce(os, "")), "windows"), "Windows", 1=1, null())
    | eval metrics_net=case(
        group="tcpin_connections" AND isnull(forwarder_class) AND match(conn, "raw") AND isnum(coalesce(destPort, dest_port)), "TCP:".coalesce(destPort, dest_port),
        group="udpin_connections" AND match("UDP:".coalesce(destPort, dest_port, port), "^UDP:[0-9]+$"), "UDP:".coalesce(destPort, dest_port, port),
        1=1, null())
    | where isnotnull(forwarder_class) OR isnotnull(metrics_net)
    | stats latest(forwarder_class) as forwarder_class, latest(conn_os) as conn_os, latest(metrics_net) as metrics_net by hostname, sourceHost, sourceIp
    | eval host_key=mvappend(hostname, sourceHost, sourceIp)
    | mvexpand host_key
    | where host_key!=""
    | eval host_key=if(match(host_key, "^[0-9.]+$"), host_key, lower(replace(host_key, "\..*$", "")))
    | stats latest(forwarder_class) as forwarder_class, latest(conn_os) as conn_os, latest(metrics_net) as metrics_net by host_key
]
| append [
    | tstats count where (index=_internal OR index=_audit) by host source
    | eval host_key=if(match(host, "^[0-9.]+$"), host, lower(replace(host, "\..*$", "")))
    | eval is_full=if(match(source, "(?i)(web_access|web_service|splunkd_ui_access|mongod|scheduler|license_usage)\.log"), 1, 0)
    | stats max(is_full) as full_instance by host_key
    | eval agent_seen=1
]
| append [
    search (index=_dsclient OR index=_dsappevent) earliest=-30d
    | eval ds_client='data.clientId'
    | where isnotnull(ds_client)
    | eval ds_cx='data.connectionId'
    | rex field=ds_cx "^connection_(?<cx_ip1>[^_]+)_\d+_(?<cx_ip2>[^_]+)_(?<cx_dns>[^_]+)_(?<cx_os>linux|windows|darwin|freebsd|solaris|aix|hpux)"
    | eval ds_ids=mvappend('data.hostname', 'data.instanceName', 'data.dns', 'data.ip', cx_dns, cx_ip1, cx_ip2)
    | eval ds_win=if(match('data.uname', "(?i)^win") OR match('data.serverClassName', "(?i)windows") OR match('data.appName', "(?i)windows") OR cx_os="windows", 1, 0)
    | eval ds_lin=if(match('data.uname', "(?i)^linux") OR match('data.serverClassName', "(?i)linux") OR match('data.appName', "(?i)nix|linux|unix") OR cx_os="linux", 1, 0)
    | stats values(ds_ids) as ds_ids max(ds_win) as ds_win max(ds_lin) as ds_lin by ds_client
    | mvexpand ds_ids
    | where isnotnull(ds_ids) AND ds_ids!=""
    | eval host_key=if(match(ds_ids, "^[0-9.]+$"), ds_ids, lower(replace(ds_ids, "\..*$", "")))
    | stats max(ds_win) as ds_win max(ds_lin) as ds_lin by host_key
    | eval ds_managed=1
]
| append [
    search index=_dsphonehome earliest=-4h
    | eval ds_client='data.clientId'
    | where isnotnull(ds_client)
    | eval ds_cx='data.connectionId'
    | rex field=ds_cx "^connection_(?<cx_ip1>[^_]+)_\d+_(?<cx_ip2>[^_]+)_(?<cx_dns>[^_]+)_(?<cx_os>linux|windows|darwin|freebsd|solaris|aix|hpux)"
    | eval ds_ids=mvappend(cx_dns, cx_ip1, cx_ip2)
    | eval ds_win=if(cx_os="windows", 1, 0), ds_lin=if(cx_os="linux", 1, 0)
    | stats values(ds_ids) as ds_ids max(ds_win) as ds_win max(ds_lin) as ds_lin by ds_client
    | mvexpand ds_ids
    | where isnotnull(ds_ids) AND ds_ids!=""
    | eval host_key=if(match(ds_ids, "^[0-9.]+$"), ds_ids, lower(replace(ds_ids, "\..*$", "")))
    | stats max(ds_win) as ds_win max(ds_lin) as ds_lin by host_key
    | eval ds_managed=1
]
| eventstats latest(forwarder_class) as forwarder_class, latest(conn_os) as conn_os, latest(metrics_net) as metrics_net, max(agent_seen) as agent_seen, max(full_instance) as full_instance, max(ds_managed) as ds_managed, max(ds_win) as ds_win, max(ds_lin) as ds_lin by host_key
| eval agent_seen=coalesce(agent_seen, 0), full_instance=coalesce(full_instance, 0), ds_managed=coalesce(ds_managed, 0)
| eval forwarder_class=coalesce(forwarder_class, if(ds_managed=1, "UF", null()))
| eventstats values(os_class) as os_classes by host
| where isnotnull(events)
| eval host_os=case(
    isnotnull(conn_os), conn_os,
    ds_win=1, "Windows",
    ds_lin=1, "Linux",
    isnotnull(mvfind(os_classes, "Windows")), "Windows",
    isnotnull(mvfind(os_classes, "Linux")), "Linux",
    1=1, os_class)
| eval net_label=coalesce(net_label, metrics_net)
| eval ingest_path=case(
    match(sourcetype, "(?i)httpevent|^aws:|^azure:|^gcp:|^google:|kube:container") OR match(source, "^http:[^/]"), "HEC / API / cloud",
    match(sourcetype, "(?i)edge.?processor|ingest.?processor"), "Edge / Ingest Processor",
    match(sourcetype, "(?i)sc4s"), "SC4S",
    forwarder_class="HF", "HF",
    forwarder_class="UF" AND host_os="Windows", "Windows UF",
    forwarder_class="UF", "Linux UF",
    host_os="Windows", "Windows UF",
    isnotnull(net_label), "Other ".net_label,
    1=1, "Other")
""".strip()

Q_TOPO_PATHS = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n| stats sum(events) as events by host, ingest_path, index"
    + "\n| sort 0 -events"
    + "\n| head 100"
    + "\n| rename host as data_source, index as splunk_index"
    + "\n| eval _color_rank=3"
    + "\n| table data_source, ingest_path, splunk_index, events, _color_rank"
)

# Category → network → ingest method → index.
# An IPv4 host becomes its /24. A hostname stays a hostname: this data has no
# address for it, so it is not given a made-up CIDR. Volume is event count.
# The search never reads a HEC token secret.
# A site is one domain, or one IPv4 /16. The domain is the last two labels,
# lowercased, so a server, its parent name, and a different case are one site.
# A short hostname joins that domain when the same server is also seen with it.
Q_TOPO_CLASSIFY = r"""
| eval octets=split(host, ".")
| eval o1=coalesce(tonumber(mvindex(octets,0)), -1), o2=coalesce(tonumber(mvindex(octets,1)), -1), o3=coalesce(tonumber(mvindex(octets,2)), -1), o4=coalesce(tonumber(mvindex(octets,3)), -1)
| eval network=if(mvcount(octets)=4 AND o1>=0 AND o1<=255 AND o2>=0 AND o2<=255 AND o3>=0 AND o3<=255 AND o4>=0 AND o4<=255 AND match(host, "^[0-9.]+"), o1.".".o2.".".o3.".0/24", host)
| eval host_site=lower(trim(coalesce(host, "unknown")))
| eval host_site=replace(host_site, "\.+$", "")
| eval host_site=if(host_site="", "unknown", host_site)
| eval site_labels=split(host_site, ".")
| eval site_n=mvcount(site_labels)
| eval site_last=mvindex(site_labels, -1)
| eval site_short=mvindex(site_labels, 0)
| eval site_ip=if(match(host_site, "^[0-9.]+$") AND site_n=4 AND o1>=0 AND o1<=255 AND o2>=0 AND o2<=255 AND o3>=0 AND o3<=255 AND o4>=0 AND o4<=255, 1, 0)
| eval site_domain=if(site_ip=0 AND site_n>=2 AND match(site_last, "^[a-z]{2,24}$"), mvindex(site_labels, -2).".".site_last, null())
| eval site_join=if(site_ip=1, "ip ".host_site, site_short)
| eventstats values(site_domain) as site_known by site_join
| eval site_domain=if(site_ip=0 AND isnull(site_domain) AND mvcount(site_known)=1, site_known, site_domain)
| eval environment=case(site_ip=1, o1.".".o2.".0.0/16", isnotnull(site_domain) AND site_domain!="", site_domain, 1=1, host_site)
| eval environment=substr(environment, 1, 80)
| fields - host_site site_labels site_n site_last site_short site_ip site_domain site_join site_known
| eval category=case(
    match(sourcetype, "(?i)paloalto|pan:traffic|pan:threat|cisco:asa|cisco:ftd|cisco:firepower|fortinet|fortigate|checkpoint|opsec|pfsense|netscreen|sonicwall|zscaler|meraki|iptables|juniper:firewall"), "Firewall",
    match(source, "(?i)paloalto|fortigate|cisco_asa|checkpoint|firepower"), "Firewall",
    host_os="Windows" OR os_class="Windows", "Windows",
    host_os="Linux" OR os_class="Linux", "Linux",
    1=1, "Other")
| eval endpoint=case(
    match(sourcetype, "(?i)o365|office365|office.365|ms:o365|m365:|exchange:online|sharepoint") OR match(source, "(?i)o365|office365"), "Microsoft 365",
    match(sourcetype, "(?i)azure:|mscs:azure") OR match(source, "(?i)azure"), "Azure",
    match(sourcetype, "(?i)aws:|cloudtrail") OR match(source, "(?i)aws:|cloudtrail"), "AWS",
    match(sourcetype, "(?i)gcp:|google:|googlecloud|gws:") OR match(source, "(?i)gcp:|googlecloud"), "Google Cloud",
    match(sourcetype, "(?i)okta") OR match(source, "(?i)okta"), "Okta",
    match(sourcetype, "(?i)proofpoint") OR match(source, "(?i)proofpoint"), "Proofpoint",
    match(sourcetype, "(?i)salesforce|sfdc:") OR match(source, "(?i)salesforce"), "Salesforce",
    match(sourcetype, "(?i)duo:|cisco:duo") OR match(source, "(?i)duo"), "Cisco Duo",
    match(sourcetype, "(?i)zscaler") OR match(source, "(?i)zscaler"), "Zscaler",
    match(sourcetype, "(?i)crowdstrike|falcon") OR match(source, "(?i)crowdstrike"), "CrowdStrike",
    match(sourcetype, "(?i)sentinelone") OR match(source, "(?i)sentinelone"), "SentinelOne",
    match(sourcetype, "(?i)carbonblack|bit9"), "Carbon Black",
    match(sourcetype, "(?i)github") OR match(source, "(?i)github"), "GitHub",
    match(sourcetype, "(?i)zoom:") OR match(source, "(?i)zoom"), "Zoom",
    match(sourcetype, "(?i)^box:|box:events") OR match(source, "(?i)box.com"), "Box",
    match(sourcetype, "(?i)slack") OR match(source, "(?i)slack"), "Slack",
    match(sourcetype, "(?i)servicenow|snow:") OR match(source, "(?i)servicenow"), "ServiceNow",
    match(sourcetype, "(?i)workday") OR match(source, "(?i)workday"), "Workday",
    match(sourcetype, "(?i)cloudflare") OR match(source, "(?i)cloudflare"), "Cloudflare",
    match(sourcetype, "(?i)akamai") OR match(source, "(?i)akamai"), "Akamai",
    match(sourcetype, "(?i)paloalto|pan:traffic|pan:threat") OR match(source, "(?i)paloalto|pan:"), "Palo Alto NGFW",
    match(sourcetype, "(?i)fortinet|fortigate") OR match(source, "(?i)fortigate"), "Fortinet",
    match(sourcetype, "(?i)cisco:asa|cisco:ftd|cisco:firepower") OR match(source, "(?i)cisco_asa|firepower"), "Cisco Firewall",
    match(sourcetype, "(?i)checkpoint|opsec") OR match(source, "(?i)checkpoint"), "Check Point",
    match(sourcetype, "(?i)apache|access_combined") OR match(source, "(?i)apache"), "Apache",
    match(sourcetype, "(?i)nginx") OR match(source, "(?i)nginx"), "Nginx",
    match(sourcetype, "(?i)kube:|kubernetes") OR match(source, "(?i)kube:"), "Kubernetes",
    match(sourcetype, "(?i)wineventlog|xmlwineventlog|winhostmon|powershell"), "Windows",
    match(sourcetype, "(?i)linux_|auditd|journald|osnix"), "Linux",
    match(sourcetype, "(?i)syslog|sc4s"), "Syslog",
    1=1, coalesce(sourcetype, host, "unknown"))
| eval endpoint=substr(endpoint, 1, 80)
| eval file_src=if(match(source, "^(/|[A-Za-z]:\\\\|(Xml)?WinEventLog|Perfmon|WinHostMon|WinRegistry|MonitorNoHandle|journald:|(ps|df|top|vmstat|iostat|lsof|netstat|who|last|lastlog|cpu|protocol|interfaces|openPorts|package|time|hardware|uptime)$)"), 1, 0)
| eval api_src=if(match(source, "^[A-Za-z][A-Za-z0-9_.+-]*://") AND NOT match(source, "(?i)^(file|monitor|tcp|udp|splunktcp|splunktcps|journald|script|fifo|batch|tail|WinEventLog|perfmon|admon|MonitorNoHandle)://"), 1, 0)
| eval api_prod=if(file_src=0 AND match(endpoint, "^(Microsoft 365|Azure|AWS|Google Cloud|Okta|Proofpoint|Salesforce|Cisco Duo|CrowdStrike|SentinelOne|Carbon Black|GitHub|Zoom|Box|Slack|ServiceNow|Workday|Cloudflare|Akamai)$"), 1, 0)
| eval ingest_method=case(
    match(sourcetype, "(?i)netflow|ipfix"), "NetFlow / IPFIX",
    match(sourcetype, "(?i)sc4s") OR ingest_path="SC4S", "SC4S",
    (match(coalesce(net_label, ""), "^UDP:") AND (isnotnull(net_proto) OR (file_src=0 AND isnull(forwarder_class)))) OR (match(sourcetype, "(?i)syslog") AND file_src=0 AND isnull(forwarder_class) AND agent_seen=0), "Syslog",
    ingest_path="Edge / Ingest Processor", "Edge Processor",
    match(sourcetype, "(?i)httpevent|kube:container") OR match(source, "(?i)^http:[^/]|firehose"), "HEC",
    api_src=1 OR api_prod=1, "API / modular input",
    forwarder_class="HF" OR ingest_path="HF", "HF",
    forwarder_class="UF" OR ingest_path="Windows UF" OR ingest_path="Linux UF", "UF",
    file_src=1 AND full_instance=1, "Local input",
    file_src=1, "UF (inferred)",
    match(coalesce(net_label, ""), "^TCP:"), "Other TCP",
    1=1, "Other")
| eval endpoint_kind=if(endpoint==sourcetype OR endpoint==host, "sourcetype", "product")
| eval family=case(endpoint_kind="product", endpoint, match(sourcetype, "^[A-Za-z0-9]+[:_]"), replace(sourcetype, "[:_].*", ""), 1=1, coalesce(sourcetype, "unknown"))
| eval family=substr(family, 1, 40)
""".strip()

Q_TOPO_MAP = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + "\n| stats sum(events) as events by endpoint, endpoint_kind, category, network, ingest_method, index, host"
    + "\n| eventstats sum(events) as endpoint_total by endpoint"
    + "\n| sort 0 endpoint_kind -endpoint_total -events"
    + "\n| streamstats count as ep_rank by endpoint"
    + "\n| where ep_rank<=8"
    + "\n| sort 0 -endpoint_total -events"
    + "\n| head 500"
    + "\n| rename host as data_source, index as splunk_index"
    + "\n| eval _color_rank=3"
    + "\n| table endpoint, endpoint_kind, category, network, ingest_method, splunk_index, data_source, events, _color_rank"
)

# Estate summary. A site is one domain, or an IPv4 /16. A sourcetype family
# is a known product, or the prefix before ":" or "_". The long tail is one
# "Other" node so the counts still include it. The browser drills in from here.
Q_TOPO_MACRO = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + "\n"
    + r"""| eventstats sum(events) as env_total by environment
| eventstats sum(events) as fam_total by family
| eventstats sum(events) as idx_total by index
| sort 0 -env_total environment
| streamstats dc(environment) as env_rank
| sort 0 -fam_total family
| streamstats dc(family) as fam_rank
| sort 0 -idx_total index
| streamstats dc(index) as idx_rank
| eval environment=if(env_rank<=8, environment, "Other sites")
| eval family=if(fam_rank<=8, family, "Other sourcetypes")
| eval splunk_index=if(idx_rank<=8, index, "Other indexes")
| stats sum(events) as events by environment, ingest_method, family, splunk_index
| eventstats sum(events) as env_events by environment
| eventstats sum(events) as fam_events by family
| eventstats sum(events) as idx_events by splunk_index
| eventstats sum(events) as method_events by ingest_method
| sort 0 -events
| head 240
| rename environment as data_source, family as endpoint
| eval _color_rank=3
| table data_source, ingest_method, endpoint, splunk_index, events, env_events, fam_events, idx_events, method_events, _color_rank
"""
)

# The map and the summary in one search. They share the tstats and metrics.log
# pass, so it runs once; topo_view says which rows belong to which.
TOPO_BASE = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
)
assert Q_TOPO_MAP.startswith(TOPO_BASE + "\n") and Q_TOPO_MACRO.startswith(TOPO_BASE + "\n")
Q_TOPO_OVERVIEW = (
    TOPO_BASE
    + "\n| appendpipe [\n"
    + Q_TOPO_MAP[len(TOPO_BASE) + 1:].rstrip()
    + '\n    | eval topo_view="map"\n]\n| appendpipe [\n    | where isnull(topo_view)\n'
    + Q_TOPO_MACRO[len(TOPO_BASE) + 1:].rstrip()
    + '\n    | eval topo_view="macro"\n]\n| where isnotnull(topo_view)'
)

# Every host, ingestion path, sourcetype, and index for the zoomable map. Each row
# also carries its site and sourcetype family, so the browser groups and opens them
# without another search. There is no top-N and no Other node.
Q_TOPO_FULL = (
    TOPO_BASE
    + "\n"
    + r"""| eval endpoint=if(match(sourcetype, "(?i)^(wineventlog|xmlwineventlog)$"), coalesce(source, sourcetype), sourcetype)
| eval endpoint=substr(coalesce(endpoint, "unknown"), 1, 80)
| stats sum(events) as events by environment, host, ingest_method, family, endpoint, index, network
| sort 0 -events
| head 20000
| rename host as data_source, index as splunk_index
| table environment, data_source, ingest_method, family, endpoint, splunk_index, network, events
"""
)

Q_TOPO_FOCUS_TREND = (
    "| tstats count as events where index=`exec_health_idx` earliest=-25h@m latest=@m by _time span=15m host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + '\n| eval st_endpoint=substr(coalesce(if(match(sourcetype, "(?i)^(wineventlog|xmlwineventlog)$"), coalesce(source, sourcetype), sourcetype), "unknown"), 1, 80)'
    + '\n| where ("$tok_topo_environment$"="*" OR environment="$tok_topo_environment$") AND ("$tok_topo_ingest$"="*" OR ingest_method="$tok_topo_ingest$") AND ("$tok_topo_family$"="*" OR family="$tok_topo_family$") AND ("$tok_topo_endpoint$"="*" OR st_endpoint="$tok_topo_endpoint$") AND ("$tok_topo_index$"="*" OR index="$tok_topo_index$")'
    + "\n| stats sum(events) as events by _time"
    + "\n| timechart span=15m sum(events) as events"
    + "\n| fillnull value=0 events"
    + "\n| streamstats window=96 current=f avg(events) as mean_vol stdev(events) as stdev_vol count as samples"
    + "\n| eval sigma=`exec_health_sigma`"
    + "\n| eval mean=if(samples>=8, round(mean_vol, 1), null())"
    + "\n| eval drop_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol-(sigma*stdev_vol), 1), null())"
    + "\n| eval burst_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol+(sigma*stdev_vol), 1), null())"
    + "\n| eval drop_bound=if(drop_bound<0, 0, drop_bound)"
    + "\n| eval outlier=case("
    + '    samples<8, "WARMUP",'
    + '    stdev_vol>0 AND events < drop_bound AND mean_vol>10, "DROP",'
    + '    stdev_vol>0 AND events > burst_bound AND events>10, "BURST",'
    + '    1=1, "OK")'
    + '\n| eval bucket=strftime(_time, "%Y-%m-%d %H:%M")'
    + "\n| table _time, bucket, events, mean, drop_bound, burst_bound, outlier"
)

Q_TCPIN_PATHS = r"""
search index=_internal sourcetype=splunkd source=*metrics.log group=tcpin_connections
| eval data_source=coalesce(sourceHost, hostname)
| eval receiver=host
| eval fwd=lower(trim(coalesce(fwdType, "")))
| eval connection=case(
    match(fwd, "^(uf|lwf)$"), "UF",
    match(fwd, "^(full|hf|hwf)$"), "HF",
    match(lower(coalesce(connectionType, "")), "raw"), "TCP raw",
    1=1, coalesce(fwdType, connectionType, "s2s"))
| where isnotnull(data_source) AND isnotnull(receiver)
| stats sum(kb) as kb, sum(tcp_eps) as eps by data_source, connection, receiver
| eval kb=round(kb, 1), eps=round(eps, 2)
| sort 0 -kb
| head 80
| eval _color_rank=3
| table data_source, connection, receiver, kb, eps, _color_rank
""".strip()

# Per-source drill-down. tok_data_source is set by clicking data_source in the
# topology table or graph (hidden token latch, no dropdown). tstats cannot
# aggregate index / splunk_server / splunk_server_group, so do not dc(index).
# Main topology searches must not reference this token.
Q_TOPO_SRC_STATS = r"""
| tstats count as events, latest(_time) as last_event, earliest(_time) as first_event, dc(sourcetype) as sourcetypes where index=`exec_health_idx` host="$tok_data_source$"
| eval data_source=replace("$tok_data_source$", "[^A-Za-z0-9._:-]", "")
| where data_source!="none" AND data_source!="" AND data_source!="*"
| eval age_min=round((now()-last_event)/60, 0)
| eval last_event=strftime(last_event, "%Y-%m-%d %H:%M:%S")
| eval first_event=strftime(first_event, "%Y-%m-%d %H:%M:%S")
| eval _color_rank=if(age_min>(`exec_health_silence_sec`/60), 1, 3)
| table data_source, first_event, last_event, events, sourcetypes, _color_rank
""".strip()

# One data source, 15-minute volume over 25 hours with its rolling mean and spread.
TOPO_SRC_SERIES = r"""| tstats count as events where index=`exec_health_idx` host="$tok_data_source$" earliest=-25h@m latest=@m by _time span=15m
| eval data_source=replace("$tok_data_source$", "[^A-Za-z0-9._:-]", "")
| where data_source!="none" AND data_source!="" AND data_source!="*"
| timechart span=15m sum(events) as events
| fillnull value=0 events
| streamstats window=96 current=f avg(events) as mean_vol stdev(events) as stdev_vol count as samples"""

Q_TOPO_SRC_TREND = (TOPO_SRC_SERIES + r"""
| eval sigma=`exec_health_sigma`
| eval mean=if(samples>=8, round(mean_vol, 1), null())
| eval drop_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol-(sigma*stdev_vol), 1), null())
| eval burst_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol+(sigma*stdev_vol), 1), null())
| eval drop_bound=if(drop_bound<0, 0, drop_bound)
| table _time, events, mean, drop_bound, burst_bound
""").strip()

Q_TOPO_SRC_OUTLIERS = (TOPO_SRC_SERIES + r"""
| where _time+900+300 <= now()
| eval sigma=`exec_health_sigma`
| eval mean_vol=round(mean_vol, 1), stdev_vol=round(stdev_vol, 1)
| eval drop_bound=round(mean_vol-(sigma*stdev_vol), 1), burst_bound=round(mean_vol+(sigma*stdev_vol), 1)
| eval z_score=if(stdev_vol>0, round((events-mean_vol)/stdev_vol, 2), 0)
| eval outlier=case(
    samples<8, "WARMUP",
    stdev_vol>0 AND events < drop_bound AND mean_vol>10, "DROP",
    stdev_vol>0 AND events > burst_bound AND events>10, "BURST",
    1=1, "OK")
| where outlier="DROP" OR outlier="BURST"
| eval _color_rank=if(outlier="DROP", 1, 2)
| eval bucket=strftime(_time, "%Y-%m-%d %H:%M")
| eval data_source=replace("$tok_data_source$", "[^A-Za-z0-9._:-]", "")
| sort -_time
| table bucket, data_source, events, mean_vol, stdev_vol, z_score, outlier, _color_rank
""").strip()


def heartbeat_learned_core(host_clause: str = "") -> str:
    """Usual gap between a host's _internal events over 7 days.

    tstats emits only buckets that had events, so the gap is the time between
    buckets that actually phoned home. A host needs 48 gaps and 24 hours of
    history. Until then the fixed heartbeat cutoff still applies.
    """
    return heartbeat_learned_stats(host_clause) + "\n" + HEARTBEAT_BANDS


# Runs to now, not @h: current_gap is measured against now(), so stopping at the
# hour would make every host look QUIET late in the hour.
def heartbeat_learned_stats(host_clause: str = "") -> str:
    where_host = f" {host_clause}" if host_clause else ""
    return (
        f"| tstats count where index=_internal{where_host} earliest=-7d@h latest=now by host _time span=5m\n"
        "| sort 0 host _time\n"
        "| streamstats current=f window=1 last(_time) as prev_beat by host\n"
        "| eval gap_sec=if(isnotnull(prev_beat), _time-prev_beat, null())\n"
        "| stats min(_time) as first_bucket, max(_time) as last_bucket, median(gap_sec) as typical_gap, perc95(gap_sec) as p95_gap, count(gap_sec) as samples by host"
    )


HEARTBEAT_BANDS = (
    "| eval history_sec=last_bucket-first_bucket, current_gap=round(now()-last_bucket, 0)\n"
    "| eval typical_gap=round(typical_gap, 0), p95_gap=round(p95_gap, 0)\n"
    "| eval ready=if(samples>=`exec_health_heartbeat_samples` AND history_sec>=86400, 1, 0)\n"
    "| eval bound_sec=if(ready=1, round(max(2*p95_gap, 3*typical_gap), 0), null())\n"
    '| eval heartbeat_band=case(ready=0, "LEARNING", current_gap>bound_sec, "QUIET", 1=1, "ON PATTERN")'
)


# Environment-wide hourly volume for the last 7 days with its predict() bound, latest hour only.
INGEST_PREDICT = r"""| tstats count as count where index=`exec_health_idx` earliest=-7d@h latest=@h by _time span=1h
| timechart span=1h sum(count) as count
| fillnull value=0 count
| predict count as prediction future_timespan=0 holdback=0 upper95=upper lower95=lower algorithm=LLP5
| tail 1"""


def liveness_head(clause: str) -> str:
    """Per host: last indexed data vs last _internal heartbeat, with ages in seconds."""
    return f"| tstats latest(_time) as last_seen where (index=`exec_health_idx` OR index=_internal) {clause} by index host\n" + LIVENESS_AGES


LIVENESS_AGES = r"""| eval kind=if(index="_internal", "heartbeat", "data")
| stats max(eval(if(kind="data", last_seen, null()))) as last_data, max(eval(if(kind="heartbeat", last_seen, null()))) as last_heartbeat by host
| eval data_age_sec=now()-last_data, heartbeat_age_sec=now()-last_heartbeat"""
# Host Heartbeat and the executive rollup must classify hosts the same way.
LIVENESS_STATE = r"""| eval state=case(
    isnull(last_data) AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "HEARTBEAT ONLY",
    data_age_sec > `exec_health_silence_sec` AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "DATA SILENT",
    (isnull(last_heartbeat) OR heartbeat_age_sec > `exec_health_silence_sec`) AND data_age_sec > `exec_health_silence_sec`, "HOST DOWN",
    data_age_sec > 900, "DELAYED",
    1=1, "OK")"""


def season_core(by: str, clause: str = "") -> str:
    """Last complete hour per host or index vs the same hour on earlier days."""
    where = f" {clause}" if clause else ""
    return (
        f"| tstats count as events where index=`exec_health_idx`{where} earliest=-8d@h latest=@h by _time span=1h {by}\n"
        '| eval hour=strftime(_time, "%H"), closed=if(_time<relative_time(now(), "@h"), 1, 0)\n'
        f"| eventstats avg(eval(if(closed=1, events, null()))) as typical, stdev(eval(if(closed=1, events, null()))) as spread, count(eval(closed=1)) as samples by {by} hour\n"
        '| where _time>=relative_time(now(), "-1h@h") AND _time<relative_time(now(), "@h")\n'
        "| eval sigma=`exec_health_sigma`\n"
        "| eval lower=round(typical-(sigma*coalesce(spread, 0)), 1), typical=round(typical, 1), spread=round(coalesce(spread, 0), 1)\n"
        '| eval season_state=case(samples<`exec_health_season_samples`, "LEARNING", spread>0 AND events<lower AND typical>10, "BELOW", 1=1, "OK")'
    )


def host_liveness_findings() -> str:
    """One finding per host: learned heartbeat, stopped input, or the fixed cutoff.

    A learned quiet heartbeat replaces the fixed host-down row. A host that is
    still on its usual cadence, with this hour below that hour's own level and
    events still arriving, is a stopped input. Hosts still learning stay on the
    fixed cutoff and the 24-hour volume check.
    """
    return (
        liveness_head("earliest=-24h latest=now") + """
| eval state=case(isnull(last_data) AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "HEARTBEAT ONLY", data_age_sec > `exec_health_silence_sec` AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "DATA SILENT", (isnull(last_data) OR data_age_sec > `exec_health_silence_sec`) AND (isnull(last_heartbeat) OR heartbeat_age_sec > `exec_health_heartbeat_sec`), "HOST DOWN", 1=1, "OK")
| append [
"""
        + heartbeat_learned_core()
        + """
| eval hb_ready=ready, hb_band=heartbeat_band, hb_gap=current_gap, hb_typical=typical_gap, hb_bound=bound_sec
| fields host hb_ready hb_band hb_gap hb_typical hb_bound
]
| append [
"""
        + season_core("host")
        + """
| eval season_events=events, season_typical=typical, season_lower=lower, season_samples=samples, season_hour=hour, season_band=season_state
| fields host season_events season_typical season_lower season_samples season_hour season_band
]
| stats max(data_age_sec) as data_age_sec, max(heartbeat_age_sec) as heartbeat_age_sec, max(hb_ready) as hb_ready, max(hb_gap) as hb_gap, max(hb_typical) as hb_typical, max(hb_bound) as hb_bound, max(season_events) as season_events, max(season_typical) as season_typical, max(season_lower) as season_lower, values(state) as state, values(hb_band) as hb_band, values(season_band) as season_band, values(season_hour) as season_hour by host
| eval keep_fixed=if(state="DATA SILENT" OR state="HEARTBEAT ONLY" OR state="HOST DOWN", 1, 0)
| eval keep_fixed=if(hb_ready=1 AND hb_band="QUIET", 0, keep_fixed)
| eval keep_fixed=if(hb_ready=1 AND hb_band="ON PATTERN" AND state="HOST DOWN", 0, keep_fixed)
| eval issue=case(hb_band="QUIET", "Heartbeat gap outside this host's usual pattern", hb_band="ON PATTERN" AND season_band="BELOW" AND season_events>0, "Host is phoning home, but this hour is below its usual ingest", keep_fixed=1 AND state="HOST DOWN", "Host down — no heartbeat and no indexed data", keep_fixed=1, "Host data silent while heartbeat is fresh", 1=1, null())
| where isnotnull(issue)
| eval severity="RED", entity=host
| eval evidence=case(hb_band="QUIET", "current_gap_sec="+tostring(hb_gap)+", typical_gap_sec="+tostring(hb_typical)+", bound_sec="+tostring(hb_bound), season_band="BELOW" AND hb_band="ON PATTERN", "hour="+season_hour+", events="+tostring(season_events)+", typical="+tostring(season_typical)+", lower="+tostring(season_lower)+", heartbeat=on pattern", 1=1, "state="+state+", data_age_sec="+tostring(data_age_sec)+", heartbeat_age_sec="+tostring(heartbeat_age_sec))
| eval suggested_fix=case(hb_band="QUIET", "This host's _internal gap is longer than its own usual gap. Check power, network, and splunkd. Do not remove the host from this app.", season_band="BELOW" AND hb_band="ON PATTERN", "The host is still phoning home on its usual cadence, but indexed events for this hour are below the same hour over the last week. Check the input, outputs.conf, and blocked queues. Hosts with fewer than a week of this hour stay on the 24-hour baseline.", state="HOST DOWN", "The host is not phoning home and not sending data. Check power, network, and splunkd. Do not remove the host from this app.", 1=1, "The UF is up but indexed data stopped. Check outputs.conf, blocked queues, sourcetype transforms, and the destination index. Restart the forwarder only after change control.")
| eval fix_type=case(hb_band="QUIET", "runbook_heartbeat_gap", season_band="BELOW" AND hb_band="ON PATTERN", "runbook_host_season", state="HOST DOWN", "runbook_host_down", 1=1, "runbook_uf")
| eval proposed_config=case(hb_band="QUIET" OR state="HOST DOWN", "none — human restores the endpoint", season_band="BELOW" AND hb_band="ON PATTERN", "none — human repairs the forwarder or input", 1=1, "none — human repairs the UF pipeline"), action="Review"
| eval _rank=case(hb_band="QUIET", 1, season_band="BELOW" AND hb_band="ON PATTERN", 2, state="HOST DOWN", 3, 1=1, 4)
| sort 0 _rank host
| head 40
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""
    )


def index_season_findings() -> str:
    return season_core("index") + r"""
| where season_state="BELOW" AND events>0
| eval issue="Index volume below the usual level for this hour", severity="RED", entity=index, evidence="hour="+hour+", events="+tostring(events)+", typical="+tostring(typical)+", lower="+tostring(lower)+", samples="+tostring(samples), suggested_fix="Compare this index at this hour with the same hour on earlier days. A flat 7-day average can call a normal night a drop. This check does not. An index with fewer than 6 days of this hour stays on the 7-day moving average.", fix_type="runbook_index_season", proposed_config="none — human reviews the index sources", action="Review"
| head 25
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""


def dq_agent_findings_core() -> str:
    """Diagnose Splunk Health traffic lights vs learned baselines.

    Emits one row per issue with a suggested fix. Covers ingestion, hosts, HEC,
    instance health, search CPU, SC4S, and Edge. The agent never writes Splunk
    configuration; humans click APPROVE or DISMISS
    before a decision is recorded in dq_agent_approvals.
    """
    host_findings = host_baseline_core() + r"""
| where baseline_state="ALERT"
| eval issue="Host volume below learned 2-sigma bound", severity="RED", entity=host, evidence="events="+tostring(events)+", mean="+tostring(mean_vol)+", lower="+tostring(lower_bound)+", z="+tostring(z_score), suggested_fix="Compare this host's sourcetypes to the prior 24 hours. Repair the stopped monitor, UF outputs.conf, or an index-time filter. Do not suppress the host without change control.", fix_type="runbook_input", proposed_config="none — human repairs the forwarder or input", action="Review"
| head 25
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""
    hec_findings = hec_state_core() + r"""
| where hec_state="ALERT"
| eval issue="HEC token silent vs learned baseline", severity="RED", entity=token_label, evidence="baseline_eps="+tostring(baseline_eps)+", recent_events="+tostring(recent_events)+", silent_min="+tostring(silent_minutes), suggested_fix="In Splunk Web open Settings > Data inputs > HTTP Event Collector and confirm this input is enabled. Then check the sender, network path, and index routing. Never paste the HEC token secret into this app.", fix_type="runbook_hec", proposed_config="none — human checks the HEC input and sender", action="Review"
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""
    return (
        r"""
| makeresults
| eval _seed=1
| append [
""" + textwrap.indent(INGEST_PREDICT, "    ") + r"""
    | where isnotnull(lower) AND count < lower
    | eval issue="Ingestion below learned predict() bound", severity="RED", entity="environment", evidence="hour_count="+tostring(count)+", predict="+tostring(round(prediction,0))+", lower="+tostring(round(lower,0)), suggested_fix="Identify which index dropped vs the 7-day seasonal baseline. Check UF/HF phone-home, HEC tokens, and syslog listeners. Do not raise the learned bound to hide a real drop.", fix_type="investigate", proposed_config="none — human investigates the dropped source", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    | tstats count as events where index=`exec_health_idx` earliest=-8d@h latest=@h by _time span=1h index
    | appendpipe [
    | streamstats window=168 current=f avg(events) as ma_7d by index
    | where _time >= relative_time(now(), "-1h@h") AND _time < relative_time(now(), "@h")
    | eval drop_pct=if(ma_7d>0, round(((ma_7d-events)/ma_7d)*100, 1), 0)
    | where drop_pct >= `exec_health_drop_red_pct` AND ma_7d>10
    | eval issue="Index volume below 7-day moving average", severity="RED", entity=index, evidence="last_hour="+tostring(events)+", ma_7d="+tostring(round(ma_7d,0))+", drop_pct="+tostring(drop_pct)+"%", suggested_fix="Confirm whether this index was expected to be quiet (maintenance, source retirement). If not, check the last forwarder or HEC route that writes here. Macro exec_health_idx can be narrowed after review.", fix_type="runbook_index", proposed_config="optional: Settings > Search macros > exec_health_idx", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
    ]
    | appendpipe [
    | where isnull(issue)
"""
        + index_season_findings().split("\n", 1)[1]
        + """    ]
    | where isnotnull(issue)
]
| append [
"""
        + host_findings
        + "]\n| append [\n"
        + hec_findings
        + "]\n| append [\n"
        + host_liveness_findings()
        + r"""
]
| append [
    search `exec_health_health_report` earliest=-15m
    | eval health_val=lower(coalesce(color, "unknown"))
    | stats latest(health_val) as health_val by host, feature
    | eval score=case(health_val="green", 2, health_val="yellow", 1, health_val="red", 0, 1=1, 1)
    | where score<2
    | eval issue="Instance health feature not GREEN", severity=if(score=0, "RED", "YELLOW"), entity=host." / ".feature, evidence="host="+host+", feature="+feature+", color="+health_val, suggested_fix="On that instance inspect the red or yellow feature (disk, buckets, splunkd). Do not clear or suppress the health report from this dashboard.", fix_type="runbook_instance", proposed_config="none — human inspects the instance feature", action="Review"
    | sort score, host, feature
    | head 25
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    | tstats count as events where index=`exec_health_idx` earliest=-15m latest=now
    | appendpipe [ stats count | where count=0 | eval events=0 ]
    | where events=0
    | eval issue="No live indexed events in the last 15 minutes", severity="RED", entity="environment", evidence="events_15m=0", suggested_fix="Check UF/HF phone-home, HEC tokens, syslog listeners, and whether macro exec_health_idx excludes the indexes that should be live.", fix_type="runbook_ingest_live", proposed_config="optional: Settings > Search macros > exec_health_idx", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    search `exec_health_license_usage` earliest=-8d@d latest=@d
    | bin _time span=1d
    | stats sum(b) as bytes by _time
    | eval daily_GB=bytes/1024/1024/1024
    | streamstats window=7 current=f avg(daily_GB) as ma_7d
    | sort 0 -_time
    | head 1
    | eval drop_pct=if(ma_7d>0, round(((ma_7d-daily_GB)/ma_7d)*100, 1), 0)
    | eval health_score=case(isnull(ma_7d), 2, drop_pct>=`exec_health_drop_red_pct`, 0, drop_pct>=`exec_health_drop_yellow_pct`, 1, 1=1, 2)
    | where health_score<2
    | eval issue="Daily ingestion below 7-day moving average", severity=if(health_score=0, "RED", "YELLOW"), entity="environment", evidence="daily_GB="+tostring(round(daily_GB,2))+", ma_7d="+tostring(round(ma_7d,2))+", drop_pct="+tostring(drop_pct)+"%", suggested_fix="Compare indexes and sourcetypes for yesterday vs the prior week. Confirm maintenance or a retired source before treating this as an outage.", fix_type="runbook_license_ma", proposed_config="none — human reviews license usage", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    search index=_introspection sourcetype=splunk_resource_usage component=Hostwide earliest=-15m
    | eval cpu_pct=coalesce('data.cpu_system_pct', 0)+coalesce('data.cpu_user_pct', 0)
    | stats avg(cpu_pct) as avg_cpu, max(cpu_pct) as max_cpu by host
    | eval avg_cpu=round(avg_cpu, 1), max_cpu=round(max_cpu, 1)
    | where max_cpu>=75
    | eval issue="Instance CPU above health bound", severity=if(max_cpu>=90, "RED", "YELLOW"), entity=host, evidence="avg_cpu="+tostring(avg_cpu)+"%, max_cpu="+tostring(max_cpu)+"%", suggested_fix="List expensive searches on this host and pause non-essential scheduled searches after change control. Do not kill user searches from this dashboard.", fix_type="runbook_sh", proposed_config="none — human manages search load", action="Review"
    | head 15
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    search index=`exec_health_sc4s_idx` `exec_health_sc4s` (error OR warn OR fail OR "connection refused" OR hang OR dropped) earliest=-15m
    | stats count as sc4s_issues, dc(sourcetype) as sourcetypes by host
    | where sc4s_issues>0
    | eval issue="SC4S / syslog errors in the last 15 minutes", severity="RED", entity=host, evidence="issues="+tostring(sc4s_issues)+", sourcetypes="+tostring(sourcetypes), suggested_fix="Check the collector process, destination port, TLS, and that the destination index exists. Use this app's SC4S view for the time series.", fix_type="runbook_sc4s", proposed_config="none — human repairs the syslog collector", action="Review"
    | sort 0 -sc4s_issues
    | head 15
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    | mstats max(queue_size_bytes) as queue_size_bytes, max(queue_max_bytes) as queue_max_bytes, rate_sum(export_destination_errors_total) as export_errors_per_sec, rate_sum(processor_events_in_total) as events_in_eps, rate_sum(processor_events_out_total) as events_out_eps where `exec_health_edge_mstats` earliest=-15m latest=now by host
    | eval queue_fill_pct=if(queue_max_bytes>0, round(queue_size_bytes/queue_max_bytes*100, 1), null())
    | eval export_errors_per_sec=round(coalesce(export_errors_per_sec, 0), 3)
    | eval events_in_eps=round(coalesce(events_in_eps, 0), 2), events_out_eps=round(coalesce(events_out_eps, 0), 2)
    | where export_errors_per_sec>0 OR queue_fill_pct>=80 OR (events_in_eps>0 AND events_out_eps=0)
    | eval issue="Edge / Ingest Processor queue or export unhealthy", severity="RED", entity=host, evidence="queue_fill_pct="+tostring(queue_fill_pct)+", export_errors_per_sec="+tostring(export_errors_per_sec)+", in_eps="+tostring(events_in_eps)+", out_eps="+tostring(events_out_eps), suggested_fix="Inspect Edge pipelines for a blocked destination or a filter that drops everything. Do not clear the queue from this dashboard.", fix_type="runbook_edge", proposed_config="none — human repairs the processor pipeline", action="Review"
    | head 15
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| where isnull(_seed)
| append [
    search index=_internal sourcetype=splunkd source=*metrics.log group=tcpin_connections earliest=-2h
    | eval entity=coalesce(sourceHost, hostname)
    | eval tool_fwdType=lower(trim(coalesce(fwdType, "")))
    | eval tool_conn=lower(trim(coalesce(connectionType, "")))
    | where isnotnull(entity)
    | stats latest(tool_fwdType) as tool_fwdType, latest(tool_conn) as tool_conn by entity
]
| append [
    search index=_internal sourcetype=splunkd (log_level=ERROR OR log_level=WARN) earliest=-2h
    | eval entity=host
    | where isnotnull(entity)
    | stats count as tool_err_count, latest(component) as tool_err_component by entity
]
| eventstats latest(tool_fwdType) as tool_fwdType, latest(tool_conn) as tool_conn, latest(tool_err_component) as tool_err_component, max(tool_err_count) as tool_err_count by entity
| where isnotnull(issue)
""".strip()
    )


AREA_HOSTS = "Hosts & instances"
AREA_FLOW = "Data flow"
AREA_HEC = "HEC tokens"
AREA_SC4S = "SC4S & Edge"


def _area_row(query: str, area: str, score: str, detail: str) -> str:
    return f'{query.strip()}\n| eval area="{area}", score={score}, detail={detail}\n| table area, score, detail'


def exec_area_rollup() -> str:
    """One row per area: the worst score and the reasons behind it.

    Reuses each detail dashboard's own search so this page cannot disagree with the
    page it summarizes. A null score means "no data" (N/A): it adds a reason but never
    changes the status. The base search window is -15m; pieces needing more set their own.
    """
    rows = [
        _area_row(
            Q_INDEXER_CLUSTER,
            AREA_HOSTS,
            'if(clustering_status="N/A", null(), health_score)',
            '"Health report: ".status_detail',
        ),
        _area_row(Q_SHC, AREA_HOSTS, 'if(shc_status="N/A", null(), health_score)', "status_detail"),
        _area_row(
            host_state_counts("earliest=-24h latest=now")
            + r"""
| stats count as n, sum(eval(if(state="DATA SILENT" OR state="HOST DOWN", hosts, 0))) as silent, sum(eval(if(state="HEARTBEAT ONLY", hosts, 0))) as heartbeat_only, sum(eval(if(state="DELAYED", hosts, 0))) as delayed, sum(hosts) as total
| fillnull value=0 silent, heartbeat_only, delayed, total
| eval with_data=total-heartbeat_only""",
            AREA_HOSTS,
            "case(with_data=0, 0, silent=0, 2, silent/with_data>0.2, 0, 1=1, 1)",
            'silent." of ".with_data." hosts silent or down, ".delayed." delayed, ".heartbeat_only." heartbeat only"',
        ),
        _area_row(
            host_baseline_core() + '\n| stats count as scored, count(eval(baseline_state="ALERT")) as alerts',
            AREA_HOSTS,
            "case(scored=0, null(), alerts>0, 1, 1=1, 2)",
            'alerts." hosts below 24-hour volume baseline"',
        ),
        _area_row(
            r"""
search index=_internal sourcetype=splunkd source=*metrics.log group=queue blocked=true
| stats count as blocked""",
            AREA_HOSTS,
            "null()",
            'blocked." blocked-queue reports"',
        ),
        _area_row(Q_LIVE, AREA_FLOW, "if(events>0, 2, 0)", 'events." events indexed in 15m"'),
        _area_row(
            Q_LICENSE_DAILY.replace(
                "search `exec_health_license_usage`",
                "search `exec_health_license_usage` earliest=-15d@d latest=@d",
                1,
            )
            + "\n| tail 1",
            AREA_FLOW,
            "health_score",
            'daily_GB." GB last complete day, ".variance_pct."% vs 7-day average"',
        ),
        _area_row(
            r"""
| tstats count where index=`exec_health_idx` earliest=-4h@h latest=now by host index
| stats dc(host) as sources, dc(index) as indexes""",
            AREA_FLOW,
            "null()",
            'sources." sources into ".indexes." indexes (4h)"',
        ),
        _area_row(
            hec_state_core()
            + '\n| stats count as tokens, count(eval(hec_state="ALERT")) as alerts, count(eval(hec_state="YELLOW")) as watch',
            AREA_HEC,
            "case(tokens=0, null(), alerts>0, 0, watch>0, 1, 1=1, 2)",
            'if(tokens=0, "No HEC token metrics", tokens." active tokens, ".alerts." silent vs baseline")',
        ),
        _area_row(
            r"""
| tstats count as events where index=`exec_health_idx` `exec_health_sc4s` earliest=-15m latest=now""",
            AREA_SC4S,
            "if(events>0, 2, null())",
            'events." syslog events in 15m"',
        ),
        # A keyword match can be message content rather than an outage, so it is YELLOW here.
        _area_row(
            Q_SC4S_ERRORS + "\n| stats count as n, sum(issues) as issues\n| fillnull value=0 issues",
            AREA_SC4S,
            "if(issues>0, 1, null())",
            'issues." syslog error or warning matches"',
        ),
        _area_row(
            Q_EDGE_QUEUE
            + "\n| stats count as processors, max(queue_fill_pct) as max_fill, sum(export_errors_per_sec) as errors\n| fillnull value=0 max_fill, errors",
            AREA_SC4S,
            "case(processors=0, null(), errors>0 OR max_fill>=80, 0, max_fill>=50, 1, 1=1, 2)",
            'if(processors=0, "No Edge Processor metrics", processors." Edge processors, queue ".max_fill."% full, ".errors." export errors/sec")',
        ),
        _area_row(
            Q_EDGE_SUMMARY,
            AREA_SC4S,
            "if(events_in_eps>0 AND events_out_eps=0, 0, null())",
            'if(events_in_eps>0, events_in_eps." events/sec into Edge, ".events_out_eps." out", null())',
        ),
    ]
    appended = "".join(f"\n| append [\n{row}\n]" for row in rows[1:])
    return (
        rows[0]
        + appended
        + r"""
| stats min(score) as _score, list(detail) as detail by area
| eval detail=mvjoin(detail, "; ")
| eval status=case(isnull(_score), "N/A", _score>=2, "GREEN", _score>=1, "YELLOW", 1=1, "RED")
| eval _color_rank=case(isnull(_score), 3, _score<1, 1, _score<2, 2, 1=1, 3)
| sort _color_rank, area
| table area, status, detail, _score, _color_rank"""
    )


EXEC_AGENT_COUNTS = r"""
| where status="open"
| stats count as open_findings, count(eval(severity="RED")) as red_findings
| eval health_score=case(red_findings>0, 0, open_findings>0, 1, 1=1, 2)
"""


def executive_overview() -> dict:
    def area_tile(title: str, ds_id: str, dashboard: str) -> dict:
        return open_dashboard(single_status(f"{title} (click to open)", ds_id, "status", "status"), dashboard)

    def area_ds(name: str, area: str) -> dict:
        return chain(name, "ds_areas", f'| where area="{area}"\n| table status')

    agent_tile = single_number("Agent findings open (click to open)", "ds_agent", "open_findings", "", None, 0)
    agent_tile["options"]["majorColor"] = "> primary | seriesByName(\"health_score\") | lastPoint() | rangeValue(healthColors)"
    agent_tile["context"] = {"healthColors": HEALTH_COLORS}
    open_dashboard(agent_tile, "data_quality_agent")

    areas_table = table("Status by area, worst first", "ds_areas", count=4)
    areas_table.pop("eventHandlers", None)

    return {
        "title": "Splunk IQ",
        "description": "High-level state of the system, rolled up from every other dashboard in this app.",
        "inputs": {},
        "dataSources": {
            "ds_areas": ds("Status by area", exec_area_rollup(), "-15m", "now"),
            "ds_overall_health": chain(
                "Overall health",
                "ds_areas",
                """
| stats min(_score) as overall_score
| eval overall_status=case(isnull(overall_score), "YELLOW", overall_score>=2, "GREEN", overall_score>=1, "YELLOW", 1=1, "RED")
""".strip(),
            ),
            "ds_area_hosts": area_ds("Hosts & instances status", AREA_HOSTS),
            "ds_area_flow": area_ds("Data flow status", AREA_FLOW),
            "ds_area_hec": area_ds("HEC status", AREA_HEC),
            "ds_area_sc4s": area_ds("SC4S and Edge status", AREA_SC4S),
            "ds_agent": ds("Open agent findings", Q_DQ_AGENT_FINDINGS + EXEC_AGENT_COUNTS, "-24h", "now"),
            "ds_license_daily": ds("License GB/day vs 7d MA", Q_LICENSE_DAILY, "-15d@d", "@d", refresh="15m"),
            "ds_live": ds("Live indexed events 15m", Q_LIVE, "-15m", "now"),
            "ds_top_indexes": ds("Top indexes by GB (7 days)", Q_TOP_INDEXES, "-7d@d", "@d", refresh="15m"),
        },
        "visualizations": {
            "viz_header": md(
                "# Splunk IQ\n"
                "**Overall health** is the worst status across the areas below. Click an area to open its dashboard. "
                "GREEN = within baseline · YELLOW = watch · RED = action required · N/A = no data for that area."
            ),
            "viz_overall": single_status("Overall health", "ds_overall_health", "overall_status", "overall_score"),
            "viz_gb": single_number("Ingestion (complete days)", "ds_license_daily", "daily_GB", " GB", spark="daily_GB", precision=2),
            "viz_var": {
                "type": "splunk.singlevalue",
                "title": "vs 7-day moving average",
                "dataSources": {"primary": "ds_license_daily"},
                "showLastUpdated": True,
                "showProgressBar": True,
                "options": {
                    "majorValue": "> primary | seriesByName(\"variance_pct\") | lastPoint()",
                    "majorColor": "> primary | seriesByName(\"health_score\") | lastPoint() | rangeValue(healthColors)",
                    "unit": "%",
                    "unitPosition": "after",
                    "sparklineDisplay": "off",
                    "trendDisplay": "off",
                    "numberPrecision": 1,
                    "majorFontSize": 32,
                },
                "context": {"healthColors": HEALTH_COLORS},
            },
            "viz_live": single_number("Indexed events (15m)", "ds_live", "events", "", spark=None, precision=0),
            "viz_area_hosts": area_tile(AREA_HOSTS, "ds_area_hosts", "host_heartbeat"),
            "viz_area_flow": area_tile(AREA_FLOW, "ds_area_flow", "data_topology"),
            "viz_area_hec": area_tile(AREA_HEC, "ds_area_hec", "hec_performance"),
            "viz_area_sc4s": area_tile(AREA_SC4S, "ds_area_sc4s", "sc4s_edge"),
            "viz_agent": agent_tile,
            "viz_areas": areas_table,
            "viz_ingest_chart": line("Daily ingestion vs 7-day moving average", "ds_license_daily", "GB / day"),
            "viz_top_indexes": pie("Top indexes by license usage (GB, last 7 days)", "ds_top_indexes"),
            "viz_footer": md(
                "Every status comes from the same searches as the dashboard it opens. "
                "Agent findings are not counted in Overall health: they are built from these same signals, "
                "and dismissing a finding should not turn the system green. "
                "Ingestion latency is on **Host Heartbeat** only, because it needs a raw event search. "
                "Tune `exec_health_*` macros in Settings > Advanced search > Search macros. "
                "Saved alerts ship **disabled**; enable them after configuring email in Splunk (do not put webhook URLs or passwords in this app)."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 90),
                block("viz_overall", 0, 90, 300, 180),
                block("viz_gb", 300, 90, 300, 180),
                block("viz_var", 600, 90, 300, 180),
                block("viz_live", 900, 90, 300, 180),
                block("viz_area_hosts", 0, 270, 240, 160),
                block("viz_area_flow", 240, 270, 240, 160),
                block("viz_area_hec", 480, 270, 240, 160),
                block("viz_area_sc4s", 720, 270, 240, 160),
                block("viz_agent", 960, 270, 240, 160),
                block("viz_areas", 0, 430, 1200, 280),
                block("viz_ingest_chart", 0, 710, 700, 300),
                block("viz_top_indexes", 700, 710, 500, 300),
                block("viz_footer", 0, 1010, 1200, 110),
            ],
            include_time=False,
        ),
    }


# ---------------------------------------------------------------------------
# Host heartbeat
# ---------------------------------------------------------------------------

Q_PHONE_HOME = (liveness_head("host=$host_filter$") + r"""
| eval last_data_received=strftime(last_data, "%Y-%m-%d %H:%M:%S")
| eval last_internal_heartbeat=strftime(last_heartbeat, "%Y-%m-%d %H:%M:%S")
| eval data_age=tostring(data_age_sec, "duration"), heartbeat_age=tostring(heartbeat_age_sec, "duration")
""" + LIVENESS_STATE + r"""
| eval _color_rank=case(state="HOST DOWN" OR state="DATA SILENT" OR state="HEARTBEAT ONLY", 1, state="DELAYED", 2, 1=1, 3)
| table host, last_data_received, last_internal_heartbeat, data_age, heartbeat_age, state, _color_rank
| sort _color_rank, host
""").strip()

def host_state_counts(clause: str) -> str:
    """Hosts per liveness state. Shared with the executive rollup so they agree."""
    return (
        liveness_head(clause) + "\n" + LIVENESS_STATE + "\n| stats count as hosts by state"
    )


Q_STATE_COUNTS = host_state_counts("host=$host_filter$")

HEARTBEAT_VIEW = r"""
| eval usual_gap=tostring(typical_gap, "duration"), current=tostring(current_gap, "duration"), bound=if(isnotnull(bound_sec), tostring(bound_sec, "duration"), "n/a")
| eval _color_rank=case(heartbeat_band="QUIET", 1, heartbeat_band="LEARNING", 2, 1=1, 3)
| table host, usual_gap, current, bound, samples, heartbeat_band, _color_rank
| sort _color_rank, host
"""

HOST_SEASON_VIEW = r"""
| eval _color_rank=case(season_state="BELOW", 1, season_state="LEARNING", 2, 1=1, 3)
| table host, hour, events, typical, lower, samples, season_state, _color_rank
| sort _color_rank, host
"""

Q_HEARTBEAT_LEARNED = heartbeat_learned_core("host=$host_filter$") + HEARTBEAT_VIEW

Q_HOST_SEASON = season_core("host", "host=$host_filter$") + HOST_SEASON_VIEW

Q_INDEX_SEASON = season_core("index") + r"""
| eval _color_rank=case(season_state="BELOW", 1, season_state="LEARNING", 2, 1=1, 3)
| table index, hour, events, typical, lower, samples, season_state, _color_rank
| sort _color_rank, index
"""

Q_HEALTH_FEATURES = (
    Q_HEALTH_BY_FEATURE
    + "\n"
    + r"""| eval status=case(score>=2, "GREEN", score>=1, "YELLOW", 1=1, "RED")
| eval _color_rank=case(score<=0, 1, score<2, 2, 1=1, 3)
| table feature, status, unhealthy_hosts, _color_rank
| sort _color_rank, feature
""".strip()
)

# tstats per host per event-time minute instead of reading every raw event. The
# lag of a minute is its newest index time minus the middle of that minute, so
# each figure is within about 30 seconds of the per-event value. The clock-ahead
# test uses the oldest index time against the end of the minute, so it never
# fires on rounding alone.
Q_LATENCY = r"""
| tstats count as events, min(_indextime) as first_indexed, max(_indextime) as last_indexed where index=`exec_health_idx` host=$host_filter$ earliest=-15m@m latest=now by host _time span=1m
| eval lag=last_indexed-(_time+30), early=first_indexed-(_time+60)
| stats sum(events) as events, avg(lag) as avg_lag, perc95(lag) as p95_lag, max(lag) as max_lag, min(early) as min_lag by host
| eval avg_lag_sec=round(avg_lag, 1), p95_lag_sec=round(p95_lag, 1), max_lag_sec=round(max_lag, 1)
| eval latency_state=case(
    min_lag < -300, "CLOCK AHEAD",
    p95_lag > 3*`exec_health_latency_sec`, "HIGH",
    p95_lag > `exec_health_latency_sec`, "DELAYED",
    1=1, "OK")
| eval _color_rank=case(latency_state="HIGH" OR latency_state="CLOCK AHEAD", 1, latency_state="DELAYED", 2, 1=1, 3)
| table host, events, avg_lag_sec, p95_lag_sec, max_lag_sec, latency_state, _color_rank
| sort _color_rank, -p95_lag_sec
""".strip()

BASELINE_VIEW = r"""
| eval current_eps=round(events/900, 2), baseline_eps=round(mean_vol/900, 2)
| eval _color_rank=case(baseline_state="ALERT", 1, baseline_state="WARMUP", 2, 1=1, 3)
| table host, events, mean_vol, stdev_vol, lower_bound, current_eps, baseline_eps, z_score, baseline_state, _color_rank
| sort _color_rank, host
"""

Q_BASELINE_ALL = host_baseline_core("host=$host_filter$") + BASELINE_VIEW

Q_HOST_LIST = r"""
| tstats count where index=`exec_health_idx` by host
| rename host as label
| eval value=label
| table label, value
| sort label
""".strip()


def host_heartbeat() -> dict:
    return {
        "title": "Host Heartbeat & Instance Health",
        "description": "Fleet liveness right now: last indexed data vs _internal heartbeat, ingestion latency, 2-sigma volume per host, plus splunkd health, CPU/memory, and blocked queues.",
        "defaults": defaults(),
        "inputs": {
            "input_global_trp": timerange("-24h@h,now"),
            "input_host": {
                "type": "input.dropdown",
                "title": "Host",
                "options": {
                    "token": "host_filter",
                    "defaultValue": "*",
                    "items": "> frame(label, value) | prepend(prependItems)",
                },
                "dataSources": {"primary": "ds_host_list"},
                "context": {"prependItems": [{"label": "All hosts", "value": "*"}]},
            },
        },
        "dataSources": {
            "ds_host_list": ds("Host picker", Q_HOST_LIST, "-24h", "now", refresh="15m"),
            "ds_phone_home": ds("Last data vs heartbeat", Q_PHONE_HOME),
            "ds_state_counts": ds("Host state counts", Q_STATE_COUNTS),
            "ds_state_ok": chain(
                "Hosts OK",
                "ds_state_counts",
                '| append [| makeresults | eval state="OK", hosts=0] | where state="OK" | stats max(hosts) as hosts',
            ),
            "ds_state_delayed": chain(
                "Hosts delayed",
                "ds_state_counts",
                '| append [| makeresults | eval state="DELAYED", hosts=0] | where state="DELAYED" | stats max(hosts) as hosts',
            ),
            "ds_state_silent": chain(
                "Hosts data silent",
                "ds_state_counts",
                '| eval keep=if(state="DATA SILENT" OR state="HEARTBEAT ONLY", 1, 0) | stats sum(eval(if(keep=1, hosts, 0))) as hosts | eval hosts=coalesce(hosts, 0)',
            ),
            "ds_state_down": chain(
                "Hosts down",
                "ds_state_counts",
                '| append [| makeresults | eval state="HOST DOWN", hosts=0] | where state="HOST DOWN" | stats max(hosts) as hosts',
            ),
            "ds_latency": ds("Ingestion latency (last 15m)", Q_LATENCY, "-15m@m", "now"),
            "ds_baseline": ds("24h streamstats baseline", Q_BASELINE_ALL, "-25h@m", "@m"),
            "ds_features": ds("Splunkd health report by feature", Q_HEALTH_FEATURES, "-15m", "now"),
            "ds_introspection": ds("Hostwide introspection", Q_INTROSPECTION),
            "ds_ingest_actions": ds("Blocked ingestion queues", Q_INGEST_ACTIONS),
        },
        "visualizations": {
            "viz_header": md(
                "# Server phone-home vs data\n"
                "A host can still write `_internal` heartbeats while **indexed data** has stopped. "
                "Baseline alerts fire when the latest 15-minute volume is **2 standard deviations** below that host's 24-hour `streamstats` mean."
            ),
            "viz_ok": single_number("OK", "ds_state_ok", "hosts", "", None, 0),
            "viz_delayed": single_number("Delayed (>15m)", "ds_state_delayed", "hosts", "", None, 0),
            "viz_silent": single_number("Data silent / heartbeat only", "ds_state_silent", "hosts", "", None, 0),
            "viz_down": single_number("Host down", "ds_state_down", "hosts", "", None, 0),
            "viz_table": table("Last data received vs last internal heartbeat", "ds_phone_home", count=30),
            "viz_latency": table("Ingestion latency: index time minus event time, last 15 minutes (seconds)", "ds_latency", count=30),
            "viz_baseline": table("Current volume vs 24-hour baseline, all hosts (streamstats window=96 @ 15m)", "ds_baseline", count=30),
            "viz_features": table("Splunkd health report by feature (last 15 minutes)", "ds_features", count=15),
            "viz_intro": table("Instance CPU and memory (_introspection)", "ds_introspection", count=15),
            "viz_ingest": line("Blocked ingestion queues (metrics.log blocked=true)", "ds_ingest_actions", "blocked reports / 5m"),
            "viz_footer": md(
                "`tstats latest(_time)` is the source of truth for last data / last heartbeat. "
                "This page is the **fleet-wide, right-now** view. For one source's history "
                "(first/last event, 24-hour trend, drop/burst buckets) and how it reaches Splunk, open **Data Topology** and click a source. "
                "**Latency** is `_indextime - _time` over the last 15 minutes (fixed window; the time picker does not change it): DELAYED above `exec_health_latency_sec`, HIGH above 3x that, CLOCK AHEAD when events are stamped more than 5 minutes in the future. "
                "Override `exec_health_silence_sec` (default 3600), `exec_health_latency_sec` (default 300) and `exec_health_sigma` (default 2) as needed."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 90),
                block("viz_ok", 0, 90, 300, 150),
                block("viz_delayed", 300, 90, 300, 150),
                block("viz_silent", 600, 90, 300, 150),
                block("viz_down", 900, 90, 300, 150),
                block("viz_table", 0, 240, 1200, 340),
                block("viz_latency", 0, 580, 1200, 320),
                block("viz_baseline", 0, 900, 1200, 360),
                block("viz_features", 0, 1260, 600, 320),
                block("viz_intro", 600, 1260, 600, 320),
                block("viz_ingest", 0, 1580, 1200, 260),
                block("viz_footer", 0, 1840, 1200, 110),
            ],
            extra_inputs=["input_host"],
        ),
    }


# ---------------------------------------------------------------------------
# HEC
# ---------------------------------------------------------------------------

def hec_state_core() -> str:
    """Per-token baseline vs recent window, zero-filled.

    Token metrics are written once per metrics_report_interval (60s) and only while
    a token is active, so a silent token has no rows at all: timechart + fillnull
    turns that absence into zeros. The window ends one minute back to absorb
    indexing lag. "recent" is the last N complete minutes; "baseline" is the
    60 minutes before that, reported as events per second.
    Shared by the dashboard and savedsearches.conf.
    """
    return r"""
search `exec_health_hec_metrics` earliest=-2h@m latest=-1m@m
| `exec_health_hec_normalize`
| timechart span=1m limit=0 useother=f sum(hec_events) as events by token
| fillnull value=0
| untable _time token events
| eval minutes_ago=round((relative_time(now(), "-1m@m")-_time)/60, 0)
| eval window=case(minutes_ago>=1 AND minutes_ago<=`exec_health_hec_silence_min`, "recent", minutes_ago>`exec_health_hec_silence_min` AND minutes_ago<=`exec_health_hec_silence_min`+60, "baseline")
| stats sum(eval(if(window="recent", events, 0))) as recent_events, sum(eval(if(window="baseline", events, 0))) as baseline_events, count(eval(window="recent" AND events=0)) as silent_minutes by token
| eval baseline_eps=round(baseline_events/3600, 2), recent_eps=round(recent_events/(60*`exec_health_hec_silence_min`), 2)
| lookup hec_token_map token OUTPUT token_name, owner
| eval token_label=coalesce(token_name, token), owner=coalesce(owner, "unmapped")
| eval hec_state=case(
    baseline_eps >= `exec_health_hec_baseline_eps` AND recent_events=0, "ALERT",
    baseline_eps >= 10 AND recent_events=0, "YELLOW",
    1=1, "OK")
""".strip()


Q_HEC_TIMECHART = r"""
search `exec_health_hec_metrics`
| `exec_health_hec_normalize`
| lookup hec_token_map token OUTPUT token_name
| eval token_label=coalesce(token_name, token)
| timechart span=5m sum(hec_events) as events by token_label
""".strip()

Q_HEC_STATE = hec_state_core() + r"""
| eval _color_rank=case(hec_state="ALERT", 1, hec_state="YELLOW", 2, 1=1, 3)
| table token, token_label, owner, recent_events, recent_eps, baseline_eps, silent_minutes, hec_state, _color_rank
| sort _color_rank, token_label
"""

# A decision closes a problem for 24 hours. A problem still firing after that is open
# again and needs a new decision, which resets the clock. The findings search only
# returns problems firing now, so this never reopens one that has gone away.
DECISION_STATUS = r"""
| lookup dq_agent_approvals finding_id OUTPUT decision AS rec_decision, decided_at AS rec_decided_at
| eval reopened=if(isnotnull(rec_decision) AND now()-strptime(rec_decided_at, "%Y-%m-%d %H:%M:%S")>=86400, 1, 0)
| eval status=case(reopened=1, "open", rec_decision="approve", "approved", rec_decision="dismiss", "dismissed", 1=1, "open")
""".rstrip()

# The click that records a decision also updates the page at once. Without this the
# queue and the write run side by side and the queue can read the lookup before the
# write lands. Only the clicked row is overridden, and only for an open row; after the
# next click the lookup (already written) is the source again.
DECISION_NOW = r"""
| eval _now_status=case(
    "$tok_row_status$"!="open" OR finding_id!="$tok_finding_id$", null(),
    "$tok_cell$"="approve", "approved",
    "$tok_cell$"="dismiss", "dismissed")
| eval status=coalesce(_now_status, status)
| fields - _now_status
""".rstrip()

Q_DQ_AGENT_FINDINGS = dq_agent_findings_core() + r"""
| eval finding_id=sha256(issue."|".entity)
| lookup dq_agent_playbooks fix_type OUTPUT playbook_name, likely_cause, confidence, tool_plan, splunk_web_path
""".rstrip() + DECISION_STATUS + r"""
| eval action=if(status="open", "Review", "Resolved")
| eval agent_thought="OBSERVE: "+issue+" on "+entity+". INVESTIGATE: "+coalesce(tool_plan, "learned baselines")+". TOOLS: fwdType="+coalesce(tool_fwdType, "n/a")+" conn="+coalesce(tool_conn, "n/a")+" err_component="+coalesce(tool_err_component, "none")+" err_count="+coalesce(tostring(tool_err_count), "0")+". HYPOTHESIZE: "+coalesce(likely_cause, "needs human review")+" (confidence "+coalesce(confidence, "n/a")+"). PROPOSE: "+suggested_fix+". ACT: wait for human APPROVE or DISMISS — never change Splunk unattended."
| lookup dq_agent_config_samples fix_type OUTPUT sample AS cfg_sample, check_command AS cfg_cmd, check_search AS cfg_search
| eval safe_entity=replace(coalesce(entity, "none"), "[^A-Za-z0-9._:/ -]", "_")
| eval cfg_sample=replace(coalesce(cfg_sample, "none"), "\{\{entity\}\}", safe_entity), cfg_cmd=replace(coalesce(cfg_cmd, "none"), "\{\{entity\}\}", safe_entity), cfg_search=replace(coalesce(cfg_search, "none"), "\{\{entity\}\}", safe_entity)
| eval cfg_sample=substr(replace(replace(replace(replace(coalesce(cfg_sample, "none"), "@@", " ; "), "\|", " [pipe] "), "`", " "), "\$", " "), 1, 700)
| eval cfg_cmd=substr(replace(replace(replace(coalesce(cfg_cmd, "none"), "\|", " [pipe] "), "`", " "), "\$", " "), 1, 300)
| eval cfg_search=substr(replace(replace(replace(coalesce(cfg_search, "none"), "\|", " [pipe] "), "`", " "), "\$", " "), 1, 500)
""" + "\n| eval cfg_sample=replace(cfg_sample, \"\\\"\", \" \")\n| eval cfg_cmd=replace(cfg_cmd, \"\\\"\", \" \")\n| eval cfg_search=replace(cfg_search, \"\\\"\", \" \")\n" + r"""
| eval ai_brief="Role: Derek+ Health Agent. Goal: diagnose Splunk infrastructure health (instance features, ingestion, silent hosts, search CPU, HEC, SC4S, Edge) and propose fixes. Hard constraint: do not apply changes; a human must approve. Issue: "+coalesce(issue, "unknown")+". Entity: "+coalesce(entity, "unknown")+". Evidence: "+coalesce(evidence, "none")+". Forwarder type: "+coalesce(tool_fwdType, "unknown")+". Connection: "+coalesce(tool_conn, "unknown")+". Recent _internal errors: "+coalesce(tostring(tool_err_count), "0")+" ("+coalesce(tool_err_component, "none")+"). Playbook: "+coalesce(playbook_name, "none")+". Likely cause: "+coalesce(likely_cause, "unknown")+". Suggested fix: "+coalesce(suggested_fix, "none")+". Splunk Web: "+coalesce(splunk_web_path, "n/a")+". Sample config to validate: "+cfg_sample+". Host check to validate: "+cfg_cmd+". Splunk check to validate: "+cfg_search+". In the sample and the checks, [pipe] stands for the pipe character. Reply in under 400 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and use the headings the answer needs, including a root cause, a confidence, and numbered admin steps. Then validate the sample config and both checks: say whether each would confirm this issue and is safe to hand to an admin. End with exactly three lines and nothing after them. SAMPLE_CHECK: pass or fail, then a short reason. FIX_CHECK: pass or fail, then a short reason. SUPPORT_TICKET: yes or no, then a short reason. Use SUPPORT_TICKET yes only when the next step is to open a Splunk support ticket. Do not request secrets or HEC token values."
| eval ai_brief=replace(replace(replace(replace(ai_brief, "\|", " [pipe] "), "`", " "), "\$", " "), "[\r\n]+", " ")
""" + "\n| eval ai_brief=replace(ai_brief, \"\\\"\", \" \")\n| eval ai_brief=substr(ai_brief, 1, 5800)\n" + r"""
| eval _color_rank=case(status!="open", 3, severity="RED", 1, severity="YELLOW", 2, 1=1, 3)
| table finding_id, severity, issue, entity, evidence, suggested_fix, fix_type, proposed_config, playbook_name, likely_cause, confidence, tool_plan, splunk_web_path, tool_fwdType, tool_conn, tool_err_component, tool_err_count, agent_thought, ai_brief, status, action, _color_rank
| sort _color_rank, issue, entity
"""

Q_HEC_TOTALS = r"""
search `exec_health_hec_metrics`
| `exec_health_hec_normalize`
| stats sum(hec_events) as events, dc(token) as tokens, sum(hec_bytes) as bytes
| fillnull value=0 events, tokens, bytes
| eval events_per_sec=round(events/3600, 1)
| eval gb=round(bytes/1024/1024/1024, 3)
""".strip()

# Failed requests log "token name=<input name>, channel=..., reply=<code>".
Q_HEC_HANDLER = r"""
search `exec_health_hec_handler`
| rex "token name=(?<token>[^,]+)"
| rex "reply=(?<reply>\d+)"
| eval token=coalesce(token, "n/a")
| eval is_error=if(log_level="ERROR" OR log_level="WARN", 1, 0)
| stats count as events, sum(is_error) as errors, values(reply) as reply_codes by token
| lookup hec_token_map token OUTPUT token_name, owner
| eval token_label=coalesce(token_name, token)
| eval _color_rank=if(errors>0, 1, 3)
| table token, token_label, owner, events, errors, reply_codes, _color_rank
| sort 0 -errors, -events
""".strip()

Q_HEC_ERRORS = r"""
search `exec_health_hec_handler` (log_level=ERROR OR log_level=WARN)
| timechart span=5m count as handler_issues
""".strip()

# HttpInputDataHandler lines look like:
# Failed processing http input, token name=<input name>, source_IP=<client>,
# reply=<n>, status_message="...", parsing_err="invalid_index='<index>'"
# token name is the HEC input name, never the token secret.
Q_HEC_PARSE = r"""
search `exec_health_hec_handler`
| rex field=_raw "token name=(?<token>[^,\s]+)"
| rex field=_raw "source_IP=(?<source_ip>[^,\s\"]+)"
| rex field=_raw "forwarded_source_IP=\"?(?<forwarded_ip>[^,\"\s]+)"
| rex field=_raw "reply=(?<reply>\d+)"
| rex field=_raw "events_processed=(?<events_processed>\d+)"
| rex field=_raw "status_message=\"(?<status_message>[^\"]*)\""
| rex field=_raw "invalid_index='(?<bad_index>[^']+)'"
| rex field=_raw "invalid_sourcetype='(?<bad_sourcetype>[^']+)'"
| rex field=_raw "sourcetype=(?<logged_sourcetype>[^,\s\"]+)"
| rex field=_raw "\bsource=(?<logged_source>[^,\s\"]+)"
| rex field=_raw "\bindex=(?<logged_index>[^,\s\"]+)"
| eval token=coalesce(token, "n/a")
| eval data_source=coalesce(forwarded_ip, source_ip, "not logged")
| eval splunk_index=coalesce(bad_index, logged_index, "not logged")
| eval sourcetype=coalesce(bad_sourcetype, logged_sourcetype, "not logged")
| eval hec_source=coalesce(logged_source, "not logged")
| eval events_processed=coalesce(events_processed, 0)
| eval reply_label=case(
    reply="0", "Success",
    reply="1", "Token disabled",
    reply="2", "Token is required",
    reply="3", "Invalid authorization",
    reply="4", "Invalid token",
    reply="5", "No data",
    reply="6", "Invalid data format",
    reply="7", "Incorrect index",
    reply="9", "Server is busy",
    reply="10", "Data channel is missing",
    reply="11", "Invalid data channel",
    reply="12", "Event field is required",
    reply="13", "Event field cannot be blank",
    reply="14", "ACK is disabled",
    reply="15", "Error in handling indexed fields",
    reply="16", "Query string authorization is not enabled",
    isnotnull(reply), "reply ".reply,
    1=1, "n/a")
| lookup hec_token_map token OUTPUT token_name
| eval token_label=coalesce(token_name, token)
""".strip()

Q_HEC_INPUT_ERRORS = (Q_HEC_PARSE + r"""
| where log_level="ERROR" OR log_level="WARN" OR (isnotnull(reply) AND reply!="0")
| stats count as errors, sum(events_processed) as events_processed, latest(status_message) as status_message by data_source, token_label, splunk_index, sourcetype, hec_source, reply_label
| eval _color_rank=1
| sort 0 -errors
| table data_source, token_label, splunk_index, sourcetype, hec_source, reply_label, errors, events_processed, status_message, _color_rank
""").strip()

Q_HEC_FLOW = (Q_HEC_PARSE + r"""
| where token!="n/a" OR data_source!="not logged"
| stats sum(events_processed) as events, count as requests, sum(eval(if(log_level="ERROR" OR log_level="WARN" OR (isnotnull(reply) AND reply!="0"), 1, 0))) as errors by data_source, token_label, splunk_index, sourcetype
| eval flow_index=if(splunk_index="not logged" AND sourcetype="not logged", "not logged", splunk_index." · ".sourcetype)
| eval _color_rank=if(errors>0, 1, 3)
| sort 0 -events, -errors
| head 80
| table data_source, token_label, splunk_index, sourcetype, flow_index, events, requests, errors, _color_rank
""").strip()


def hec_performance() -> dict:
    return {
        "title": "HEC Token Performance",
        "description": "HTTP Event Collector throughput per token with 1-hour rolling-window silence detection.",
        "defaults": defaults(),
        "inputs": {"input_global_trp": timerange("-4h@h,now")},
        "dataSources": {
            "ds_hec_time": ds("HEC events by token", Q_HEC_TIMECHART),
            "ds_hec_state": ds("HEC token state", Q_HEC_STATE, "-2h@m", "-1m@m"),
            "ds_hec_totals": ds("HEC totals", Q_HEC_TOTALS, "-1h", "now"),
            "ds_hec_handler": ds("HttpInputDataHandler by token", Q_HEC_HANDLER),
            "ds_hec_errors": ds("HttpInputDataHandler issues", Q_HEC_ERRORS),
            "ds_hec_alert_count": chain(
                "HEC alert count",
                "ds_hec_state",
                '| where hec_state="ALERT" | stats count as alerts',
            ),
        },
        "visualizations": {
            "viz_header": md(
                "# HEC token performance\n"
                "Throughput comes from the per-token HEC metrics in `_introspection` (`http_event_collector_metrics`, field `data.token_name`). "
                "A token whose previous hour averaged **100+ events/sec** (macro `exec_health_hec_baseline_eps`) and has sent **nothing for the last 5 complete minutes** is **ALERT**. "
                "Map token input names to friendly names in `lookups/hec_token_map.csv` — never put HEC token secrets in that file."
            ),
            "viz_tokens": single_number("Active tokens (1h)", "ds_hec_totals", "tokens", "", None, 0),
            "viz_eps": single_number("HEC events / sec (1h)", "ds_hec_totals", "events_per_sec", "", None, 1),
            "viz_gb": single_number("HEC volume (1h)", "ds_hec_totals", "gb", " GB", None, 3),
            "viz_alerts": single_number("Tokens in ALERT", "ds_hec_alert_count", "alerts", "", None, 0),
            "viz_time": area("HEC events by token", "ds_hec_time", "events / 5m"),
            "viz_state": table("Token: last 5 minutes vs previous hour", "ds_hec_state", count=25),
            "viz_errors": line("HttpInputDataHandler errors / warnings", "ds_hec_errors", "issues"),
            "viz_handler": table("Failed HEC requests by token (HttpInputDataHandler)", "ds_hec_handler", count=20),
            "viz_footer": md(
                "Populate `hec_token_map.csv` with `token,token_name,owner`, where `token` is the HEC input name exactly as it appears in `data.token_name`. Never store the HEC token **value** (the secret) in the lookup."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 110),
                block("viz_tokens", 0, 110, 300, 150),
                block("viz_eps", 300, 110, 300, 150),
                block("viz_gb", 600, 110, 300, 150),
                block("viz_alerts", 900, 110, 300, 150),
                block("viz_time", 0, 260, 1200, 300),
                block("viz_state", 0, 560, 1200, 320),
                block("viz_errors", 0, 880, 600, 280),
                block("viz_handler", 600, 880, 600, 280),
                block("viz_footer", 0, 1160, 1200, 90),
            ]
        ),
    }


# ---------------------------------------------------------------------------
# SC4S + Edge / Ingest Processor
# ---------------------------------------------------------------------------

Q_SC4S_TIME = r"""
| tstats count as events where index=`exec_health_idx` `exec_health_sc4s` by _time span=5m sourcetype
| timechart span=5m sum(events) as events by sourcetype
""".strip()

Q_SC4S_HOSTS = r"""
| tstats count as events where index=`exec_health_idx` `exec_health_sc4s` by host sourcetype
| sort 0 -events
| head 50
| eval _color_rank=3
""".strip()

Q_SC4S_ERRORS = r"""
search index=`exec_health_sc4s_idx` `exec_health_sc4s` (error OR warn OR fail OR "connection refused" OR hang OR dropped)
| stats count as issues by host, sourcetype
| eval _color_rank=if(issues>0, 1, 3)
| sort 0 -issues
""".strip()

Q_SC4S_ERR_TIME = r"""
search index=`exec_health_sc4s_idx` `exec_health_sc4s` (error OR warn OR fail OR "connection refused")
| timechart span=5m count as sc4s_issues
""".strip()

Q_EDGE_THROUGHPUT = r"""
| mstats rate_sum(processor_events_in_total) as events_in_eps, rate_sum(processor_events_out_total) as events_out_eps, rate_sum(processor_bytes_in_total) as bytes_in_eps, rate_sum(processor_bytes_out_total) as bytes_out_eps where `exec_health_edge_mstats` by host span=5m
| eval filter_efficiency_pct=if(events_in_eps>0, round(((events_in_eps-events_out_eps)/events_in_eps)*100, 2), 0)
| eval dropped_or_filtered_eps=round(events_in_eps-events_out_eps, 2)
| eval events_in_eps=round(events_in_eps, 2), events_out_eps=round(events_out_eps, 2)
| eval _color_rank=case(events_in_eps>0 AND events_out_eps=0, 1, filter_efficiency_pct>50, 2, 1=1, 3)
""".strip()

Q_EDGE_SUMMARY = r"""
| mstats rate_sum(processor_events_in_total) as events_in_eps, rate_sum(processor_events_out_total) as events_out_eps, rate_sum(processor_bytes_in_total) as bytes_in_eps, rate_sum(processor_bytes_out_total) as bytes_out_eps where `exec_health_edge_mstats`
| appendpipe [ stats count | where count=0 | eval events_in_eps=0, events_out_eps=0, bytes_in_eps=0, bytes_out_eps=0 ]
| fillnull value=0 events_in_eps, events_out_eps, bytes_in_eps, bytes_out_eps
| eval filter_efficiency_pct=if(events_in_eps>0, round(((events_in_eps-events_out_eps)/events_in_eps)*100, 2), 0)
| eval events_in_eps=round(events_in_eps, 2), events_out_eps=round(events_out_eps, 2)
| eval bytes_in_mbps=round(bytes_in_eps/1024/1024, 3)
""".strip()

Q_EDGE_QUEUE = r"""
| mstats max(queue_size_bytes) as queue_size_bytes, max(queue_max_bytes) as queue_max_bytes, rate_sum(export_destination_errors_total) as export_errors_per_sec where `exec_health_edge_mstats` by host
| eval queue_mb=round(queue_size_bytes/1024/1024, 2)
| eval queue_fill_pct=if(queue_max_bytes>0, round(queue_size_bytes/queue_max_bytes*100, 1), null())
| eval export_errors_per_sec=round(coalesce(export_errors_per_sec, 0), 3)
| eval _color_rank=case(export_errors_per_sec>0 OR queue_fill_pct>=80, 1, queue_fill_pct>=50, 2, 1=1, 3)
| table host, queue_mb, queue_fill_pct, export_errors_per_sec, _color_rank
""".strip()

Q_EDGE_LOGS = r"""
search index=_internal (source="*edge.log" OR sourcetype=edge OR sourcetype=*edge*processor* OR component=IngestActions OR component=IngestProcessor)
| eval is_drop=if(match(_raw, "(?i)drop|filter|sending_queue is full"), 1, 0)
| stats count as events, sum(is_drop) as drop_mentions by sourcetype, host
| eval _color_rank=if(drop_mentions>0, 1, 3)
| sort 0 -drop_mentions, -events
""".strip()

Q_INDEXED_COMPARE = r"""
| tstats count as indexed_events where index=`exec_health_idx` by _time span=5m
| timechart span=5m sum(indexed_events) as indexed_events
""".strip()

Q_INGEST_ACTIONS = r"""
search index=_internal sourcetype=splunkd source=*metrics.log group=queue blocked=true
| timechart span=5m limit=10 count as blocked_reports by name
""".strip()


def sc4s_edge() -> dict:
    return {
        "title": "SC4S Syslog & Edge/Ingest Processors",
        "description": "Syslog/SC4S source volume plus Edge Processor in-flight vs indexed volume and filter efficiency.",
        "defaults": defaults(),
        "inputs": {"input_global_trp": timerange("-4h@h,now")},
        "dataSources": {
            "ds_sc4s_time": ds("SC4S / syslog over time", Q_SC4S_TIME),
            "ds_sc4s_hosts": ds("Events per syslog source", Q_SC4S_HOSTS),
            "ds_sc4s_errors": ds("SC4S container issues", Q_SC4S_ERRORS),
            "ds_sc4s_err_time": ds("SC4S issues over time", Q_SC4S_ERR_TIME),
            "ds_edge_summary": ds("Edge Processor summary", Q_EDGE_SUMMARY),
            "ds_edge_tp": ds("Edge throughput by host", Q_EDGE_THROUGHPUT),
            "ds_edge_queue": ds("Edge queues and export errors", Q_EDGE_QUEUE),
            "ds_edge_logs": ds("Edge / ingest processor logs", Q_EDGE_LOGS),
            "ds_indexed": ds("Indexed events reaching indexers", Q_INDEXED_COMPARE),
        },
        "visualizations": {
            "viz_header": md(
                "# SC4S and Edge / Ingest Processors\n"
                "Left side watches **syslog/SC4S** volume per source host (load-balancer hang = flatline). "
                "Right side compares **Edge Processor in vs out** (`mstats rate_sum` on `_metrics`) with **events reaching indexers**."
            ),
            "viz_ep_in": single_number("Edge events in / sec", "ds_edge_summary", "events_in_eps", "", None, 2),
            "viz_ep_out": single_number("Edge events out / sec", "ds_edge_summary", "events_out_eps", "", None, 2),
            "viz_filter": single_number("Filter efficiency", "ds_edge_summary", "filter_efficiency_pct", " %", None, 1),
            "viz_mbps": single_number("Edge bytes in", "ds_edge_summary", "bytes_in_mbps", " MB/s", None, 3),
            "viz_sc4s_time": area("SC4S / syslog events by sourcetype", "ds_sc4s_time", "events / 5m"),
            "viz_indexed": line("Events reaching indexers (tstats)", "ds_indexed", "indexed events / 5m"),
            "viz_sc4s_hosts": table("Events per source (host)", "ds_sc4s_hosts", count=20),
            "viz_sc4s_err_time": line("SC4S error / warn rate", "ds_sc4s_err_time", "issues"),
            "viz_sc4s_errors": table("SC4S container / syslog issues", "ds_sc4s_errors", count=15),
            "viz_edge_tp": table("Edge Processor in vs out (filter efficiency)", "ds_edge_tp", count=15),
            "viz_edge_queue": table("Edge queue fill and export errors", "ds_edge_queue", count=15),
            "viz_edge_logs": table("Edge / Ingest Processor _internal logs", "ds_edge_logs", count=15),
            "viz_footer": md(
                "Edge metrics come from the `_metrics` index (`processor_events_in_total` and related counters, macro `exec_health_edge_mstats`); grant the viewing role access to `_metrics` on Splunk Cloud. "
                "If those panels are empty or error, Edge Processor is not writing metrics to this stack — use `_internal` logs instead. "
                "**Filter efficiency** = `(events_in - events_out) / events_in`. High values mean pipelines are dropping or routing away from indexers. "
                "SC4S error scans use macro `exec_health_sc4s_idx` (default `*`). Narrow it on Cloud to avoid expensive `index=*` event searches."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 100),
                block("viz_ep_in", 0, 100, 300, 150),
                block("viz_ep_out", 300, 100, 300, 150),
                block("viz_filter", 600, 100, 300, 150),
                block("viz_mbps", 900, 100, 300, 150),
                block("viz_sc4s_time", 0, 250, 600, 280),
                block("viz_indexed", 600, 250, 600, 280),
                block("viz_sc4s_hosts", 0, 530, 600, 300),
                block("viz_edge_tp", 600, 530, 600, 300),
                block("viz_sc4s_err_time", 0, 830, 600, 250),
                block("viz_sc4s_errors", 600, 830, 600, 250),
                block("viz_edge_queue", 0, 1080, 600, 280),
                block("viz_edge_logs", 600, 1080, 600, 280),
                block("viz_footer", 0, 1360, 1200, 120),
            ]
        ),
    }


def data_topology() -> dict:
    return {
        "title": "Data Topology",
        "description": "Click a data source for latest event, volume, trend, and drop/burst outliers.",
        "defaults": defaults(),
        "inputs": {
            "input_global_trp": timerange("-4h@h,now"),
            "input_source": {
                "type": "input.text",
                "title": "Selected data source (set by clicking data_source)",
                "options": {"token": "tok_data_source", "defaultValue": "none"},
            },
        },
        "dataSources": {
            "ds_topo_paths": ds("Indexed source → ingest → index", Q_TOPO_PATHS),
            "ds_topo_sankey": chain(
                "Indexed flow sankey",
                "ds_topo_paths",
                """
| eval source=data_source, target=ingest_path, value=events
| appendpipe [
    eval source=ingest_path, target=splunk_index, value=events
    | fields source, target, value
]
| stats sum(value) as value by source, target
| eval value=tonumber(value)
| where value>0 AND isnotnull(source) AND isnotnull(target)
| table source, target, value
""".strip(),
            ),
            "ds_topo_counts": chain(
                "Topology counts",
                "ds_topo_paths",
                "| stats dc(data_source) as sources, dc(ingest_path) as ingest_paths, dc(splunk_index) as indexes, sum(events) as events",
            ),
            "ds_topo_src_stats": ds("Selected source latest and totals", Q_TOPO_SRC_STATS),
            "ds_topo_src_trend": ds("Selected source 24h trend", Q_TOPO_SRC_TREND, "-25h@m", "@m"),
            "ds_topo_src_outliers": ds("Selected source drop/burst outliers", Q_TOPO_SRC_OUTLIERS, "-25h@m", "@m"),
            "ds_tcpin": ds("Forwarder → indexer connections", Q_TCPIN_PATHS),
            "ds_tcpin_sankey": chain(
                "Forwarder flow sankey",
                "ds_tcpin",
                """
| eval source=data_source, target=receiver, value=kb
| where isnotnull(source) AND isnotnull(target) AND value>0
| stats sum(value) as value by source, target
| fields source, target, value
""".strip(),
            ),
            "ds_tcpin_counts": chain(
                "Forwarder connection counts",
                "ds_tcpin",
                "| stats dc(data_source) as forwarders, dc(receiver) as receivers, sum(kb) as kb",
            ),
            "ds_topo_link": chain(
                "Indexed topology nodes only",
                "ds_topo_paths",
                "| table data_source, ingest_path, splunk_index",
            ),
        },
        "visualizations": {
            "viz_header": md(
                "# Data topology\n"
                "How servers and data sources reach Splunk: **data source → ingest path → index**, "
                "plus **forwarder → indexer** from `_internal` `tcpin_connections`. "
                "**Click a data_source** in the flow diagram or the forwarder table for latest event, totals, "
                "24-hour trend, and sudden drops or bursts. Search does not open."
            ),
            "viz_sources": single_number("Data sources", "ds_topo_counts", "sources", "", None, 0),
            "viz_paths": single_number("Ingest paths", "ds_topo_counts", "ingest_paths", "", None, 0),
            "viz_indexes": single_number("Destination indexes", "ds_topo_counts", "indexes", "", None, 0),
            "viz_fwds": single_number("Forwarders (tcpin)", "ds_tcpin_counts", "forwarders", "", None, 0),
            "viz_link": drill_source(
                linkgraph(
                    "Top source → path → index flows — click data_source",
                    "ds_topo_link",
                    ["data_source", "ingest_path", "splunk_index"],
                )
            ),
            "viz_sankey": sankey("Volume flow (events) through ingest paths", "ds_topo_sankey"),
            "viz_src_header": md(
                "## Selected data source\n"
                "Click a **data_source** above. First/latest event and totals follow the time picker; "
                "whether the host is alive right now is on **Host Heartbeat**. "
                "Trend and outliers use the last **24 hours** at 15-minute buckets vs that source's "
                "`streamstats` mean ± `exec_health_sigma` (default 2). "
                "**DROP** = sudden traffic loss. **BURST** = sudden spike. Empty panels mean nothing is selected yet."
            ),
            "viz_src_stats": table("First event, latest event, and totals", "ds_topo_src_stats", count=1),
            "viz_src_trend": line("Event trend vs 24-hour mean and 2σ bounds", "ds_topo_src_trend", "events / 15m"),
            "viz_src_outliers": table("Sudden drops and traffic bursts (2σ)", "ds_topo_src_outliers", count=20),
            "viz_tcpin_sankey": sankey("Forwarder → indexer volume (KB)", "ds_tcpin_sankey"),
            "viz_tcpin_table": drill_source(table("Forwarder connections (metrics.log tcpin) — click data_source", "ds_tcpin", count=15)),
            "viz_footer": md(
                "Ingest path: **Windows UF** / **Linux UF** / **HF** from `tcpin_connections` `fwdType` plus Windows vs Linux sourcetype. "
                "**Other** uses **TCP:port** or **UDP:port** from `source` (for example `udp:514`) or from `_internal` `udpin_connections` / raw TCP. "
                "HEC, SC4S, and Edge stay as their own paths; per-token detail is on **HEC Token Performance**. Source drill-down is `tstats` by `host`. "
                "Narrow `exec_health_idx` if the source list is too large."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 90),
                block("viz_sources", 0, 90, 300, 140),
                block("viz_paths", 300, 90, 300, 140),
                block("viz_indexes", 600, 90, 300, 140),
                block("viz_fwds", 900, 90, 300, 140),
                block("viz_link", 0, 230, 1200, 420),
                block("viz_sankey", 0, 650, 1200, 320),
                block("viz_src_header", 0, 970, 1200, 90),
                block("viz_src_stats", 0, 1060, 1200, 150),
                block("viz_src_trend", 0, 1210, 1200, 280),
                block("viz_src_outliers", 0, 1490, 1200, 260),
                block("viz_tcpin_sankey", 0, 1750, 1200, 300),
                block("viz_tcpin_table", 0, 2050, 1200, 280),
                block("viz_footer", 0, 2330, 1200, 110),
            ],
        ),
    }


Q_DQ_AGENT_STATUS = r"""
| eval _gate="$tok_cell$|$tok_row_status$"
""".rstrip() + DECISION_STATUS + DECISION_NOW + r"""
| where status="open"
| stats count as issues, count(eval(severity="RED")) as red_issues
| eval agent_status=case(red_issues>0, "RED", issues>0, "YELLOW", 1=1, "GREEN")
| appendpipe [ stats count | where count=0 | eval issues=0, agent_status="GREEN" ]
"""



# Only writes when APPROVE/DISMISS is chosen. Empty results skip appendpipe, so
# page load does not rewrite the lookup (that long job was getting cancelled).
Q_DQ_SAVE_DECISION = r"""
| makeresults
| eval finding_id="$tok_finding_id$", cell="$tok_cell$", row_status="$tok_row_status$"
| eval decision=case(cell="approve" OR cell="dismiss", cell)
| where isnotnull(decision) AND row_status="open" AND finding_id!="none" AND finding_id!="" AND finding_id!="placeholder"
| eval actor="human_dashboard", decided_at=strftime(now(), "%Y-%m-%d %H:%M:%S"), note="human_in_the_loop", entity="none"
| eval _key=finding_id
| table _key, finding_id, decision, actor, decided_at, note, entity
| appendpipe [
    | outputlookup append=true dq_agent_approvals
]
| where finding_id="$tok_finding_id$"
| eval _color_rank=if(decision="approve" OR decision="dismiss", 3, 2)
| table decided_at, finding_id, decision, actor, _color_rank
"""

Q_DQ_RECORDED_READ = r"""
| inputlookup dq_agent_approvals
| eval _gate="$tok_cell$|$tok_row_status$"
| where finding_id="$tok_finding_id$" AND "$tok_finding_id$"!="none" AND finding_id!="placeholder"
| eval decision_state=if(now()-strptime(decided_at, "%Y-%m-%d %H:%M:%S")>=86400, "reopened: needs a new decision", "current")
| eval _color_rank=case(decision_state!="current", 2, decision="approve" OR decision="dismiss", 3, 1=1, 2)
| table decided_at, finding_id, decision, decision_state, actor, _color_rank
"""

Q_DQ_AGENT_ASK = r"""
| eval q=lower("$tok_ask$")
| eval q=replace(q, "[^a-z0-9 ]", "")
| where q="all" OR q="" OR like(lower(issue." ".entity." ".coalesce(likely_cause, "")." ".suggested_fix." ".coalesce(fix_type, "")), "%".q."%")
"""

# A problem is RECURRING when an AI suggestion for the same finding_id (issue + entity)
# was saved at least 24 hours ago. Same-day retries of one incident do not count.
RECUR_HISTORY = r"""
| join type=left finding_id [
    | inputlookup dq_agent_ai_suggestions
    | where now()-strptime(suggested_at, "%Y-%m-%d %H:%M:%S")>=86400
    | sort 0 -suggested_at
    | stats first(suggestion) AS previous_suggestion, first(suggested_at) AS previous_at, last(suggested_at) AS first_suggested_at, count AS earlier_suggestions by finding_id
]
| eval recurring=if(isnotnull(first_suggested_at), "RECURRING", "no")
""".rstrip()

Q_DQ_QUEUE_VIEW = r"""
| eval _gate="$tok_cell$|$tok_row_status$"
""" .rstrip() + RECUR_HISTORY + r"""
""".rstrip() + DECISION_STATUS + DECISION_NOW + r"""
| eval recurring=if(reopened=1, "RECURRING", recurring)
| eval approve=if(status="open", "Approve", "—"), dismiss=if(status="open", "Dismiss", "—")
| eval _color_rank=case(status!="open", 3, severity="RED", 1, severity="YELLOW", 2, 1=1, 3)
| eval fix=coalesce(suggested_fix, "")
| eval fix=if(len(fix)>80, substr(fix,1,80)."...", fix)
| eval _finding_id=finding_id, _ai_brief=ai_brief, _ai_auto="ask"
| eventstats count(eval(status="open")) as issues, count(eval(status="open" AND severity="RED")) as red_issues
| eval agent_status=case(red_issues>0, "RED", issues>0, "YELLOW", 1=1, "GREEN")
| eval where_to_act=coalesce(splunk_web_path, "Open the matching dashboard in this app")
| table severity, issue, entity, fix, recurring, confidence, status, approve, dismiss, likely_cause, suggested_fix, where_to_act, evidence, playbook_name, fix_type, agent_status, issues, _finding_id, _ai_brief, _ai_auto, _color_rank
"""

Q_DQ_PICKER = r"""
| eval label=severity." · ".issue." — ".entity
| eval value=finding_id
| table label, value
"""

Q_DQ_SUGGESTION = r"""
| where finding_id="$tok_finding_id$" AND "$tok_finding_id$"!="none" AND finding_id!=""
| eval _gate="$tok_cell$|$tok_row_status$"
""".rstrip() + DECISION_STATUS + DECISION_NOW + r"""
| eval _color_rank=case(status!="open", 3, severity="RED", 1, severity="YELLOW", 2, 1=1, 3)
| eval where_to_act=coalesce(splunk_web_path, "Open the matching dashboard in this app")
| table severity, issue, entity, likely_cause, suggested_fix, where_to_act, evidence, confidence, playbook_name, status, _color_rank
"""

# The HTML page's sample: a lookup read only. The page already has the row's
# fix_type and entity, so it does not rerun the findings search.
Q_DQ_SAMPLE_LOOKUP = r"""
| inputlookup dq_agent_config_samples where fix_type="$tok_fix_type$"
| eval entity="$tok_entity$"
| eval safe_entity=replace(entity, "[^A-Za-z0-9._:/ -]", "_")
| eval rows="File|".conf_file."@@Goes in|".where_it_goes."@@Splunk Cloud|".cloud_note."@@Sample|".replace(sample, "@@", "@@Sample|")."@@Check on the host|".check_command."@@Check in Splunk|".check_search
| eval rows=split(replace(rows, "\{\{entity\}\}", safe_entity), "@@")
| mvexpand rows
| rex field=rows "^(?<part>[^|]*)\|(?<text>.*)"
| where text!="none"
| table part, text
| appendpipe [
    | stats count
    | where count=0
    | eval part="Sample", text="Select a row in the work queue to see a sample config for that problem."
    | fields - count
]
| eval _color_rank=3
"""

# One table row per line so the sample reads top to bottom. Samples are templates that
# a human adapts; nothing here writes config. The entity comes from event data, so it
# is reduced to safe characters before it goes into a template.
Q_DQ_CONFIG_SAMPLE = r"""
| where finding_id="$tok_finding_id$" AND "$tok_finding_id$"!="none"
| lookup dq_agent_config_samples fix_type OUTPUT conf_file, where_it_goes, cloud_note, sample, check_command, check_search
| where isnotnull(sample)
| eval safe_entity=replace(entity, "[^A-Za-z0-9._:/ -]", "_")
| eval rows="File|".conf_file."@@Goes in|".where_it_goes."@@Splunk Cloud|".cloud_note."@@Sample|".replace(sample, "@@", "@@Sample|")."@@Check on the host|".check_command."@@Check in Splunk|".check_search
| eval rows=split(replace(rows, "\{\{entity\}\}", safe_entity), "@@")
| mvexpand rows
| rex field=rows "^(?<part>[^|]*)\|(?<text>.*)"
| where text!="none"
| table part, text
| appendpipe [
    | stats count
    | where count=0
    | eval part="Sample", text="Select a row in the work queue to see a sample config for that problem."
    | fields - count
]
| eval _color_rank=3
"""

# AI provider SPL shared by every search that reads the saved config or calls derekaiping.
# The saved KV row wins; until the UI saves one, the exec_health_ai_* macros apply.
AI_CFG_LOOKUP = r"""| lookup dq_agent_ai_config stanza OUTPUT mode, provider, model, endpoint, api_key, updated_at"""
AI_CFG_DEFAULTS = r"""| eval _updated=coalesce(tostring(updated_at), "0")
| eval used_ui=if(_updated="0" OR _updated="", 0, 1)
| eval mode=if(used_ui=0, "`exec_health_ai_mode`", coalesce(mode, "off"))
| eval provider=if(used_ui=0, "`exec_health_ai_provider`", coalesce(provider, "none"))
| eval model=if(used_ui=0, "`exec_health_ai_model`", coalesce(model, "none"))
| eval endpoint=if(used_ui=0, "`exec_health_ai_endpoint`", coalesce(endpoint, "none"))"""
AI_KEY_OK = r"""| eval key_ok=if(isnotnull(api_key) AND api_key!="" AND api_key!="none", 1, 0)"""
AI_ANTHROPIC_FIX = r"""| eval endpoint=if(provider="anthropic" AND NOT match(lower(coalesce(endpoint, "")), "anthropic"), "https://api.anthropic.com/v1/messages", endpoint)
| eval model=if(provider="anthropic" AND (NOT match(lower(coalesce(model, "")), "^claude") OR lower(coalesce(model, ""))="claude-opus-4" OR match(lower(coalesce(model, "")), "^claude-3-")), "claude-haiku-5-5", model)"""
AI_PROVIDER_LOOKUP = r"""| lookup dq_agent_ai_providers provider OUTPUT default_endpoint
| eval endpoint=if(endpoint="none" OR isnull(endpoint) OR endpoint="", coalesce(default_endpoint, "none"), endpoint)"""
AI_SAVE_LATCH = r"""| eval save="$tok_cfg_save$"
| eval key_len=tonumber(mvindex(split(save, "|"), 3))
| eval want="save|".replace(lower("$tok_cfg_provider$"), "[^a-z]", "")."|".replace("$tok_cfg_model$", "[^A-Za-z0-9._-]", "")."|".tostring(key_len)"""
AI_FORM_CHOICE = r"""| eval provider=replace(lower("$tok_cfg_provider$"), "[^a-z]", "")
| eval provider=if(provider="openai" OR provider="cisco" OR provider="azure" OR provider="anthropic" OR provider="custom", provider, "none")
| eval model=replace("$tok_cfg_model$", "[^A-Za-z0-9._-]", "")
| eval model=if(model="" OR isnull(model), "none", model)"""
AI_SETUP_FLAGS = r"""| eval key_state=if(isnotnull(api_key) AND api_key!="" AND api_key!="none", "SET", "MISSING")
| eval model_ok=if(isnotnull(model) AND model!="" AND model!="none", 1, 0)
| eval endpoint_ok=if(isnotnull(endpoint) AND endpoint!="" AND endpoint!="none", 1, 0)"""
AI_SETUP_STATE = r"""| eval setup_reason=case(
    mode!="provider" OR provider="none" OR provider="", "Local only. No provider is saved.",
    key_state!="SET", "Setup incomplete: API key is missing. Enter a key and click SAVE.",
    model_ok=0, "Setup incomplete: model is missing. Enter a model id and click SAVE.",
    endpoint_ok=0, "Setup incomplete: ".coalesce(provider_label, provider)." has no endpoint. Set default_endpoint in the provider catalog, then SAVE again.",
    1=1, "Ready. Provider ".coalesce(provider_label, provider).", model ".model.", key SET.")
| eval ai_status=case(
    mode!="provider" OR provider="none" OR provider="", "LOCAL",
    key_state="SET" AND model_ok=1 AND endpoint_ok=1, "READY",
    1=1, "FAILED")"""
AI_TEXT_REPLY = r"""| eval status=if(ai_result="replied", "replied", "failed")
| eval reply=if(ai_result="replied", ai_reply, "none")
| eval cleanup_error=if(ai_result="replied", "none", coalesce(ai_error, "no reply"))
| fields - api_key
| eval _color_rank=if(status="replied", 3, 1)
| table status, reply, cleanup_error, provider, model, _color_rank"""
AI_CFG_RESOLVE = "\n".join((AI_CFG_LOOKUP, AI_CFG_DEFAULTS, AI_KEY_OK))
AI_PROVIDER_ENDPOINT = "\n".join((AI_PROVIDER_LOOKUP, AI_ANTHROPIC_FIX))


def ai_text_ask(brief: str) -> str:
    """Click-only AI ask on $tok_ai_brief$ facts. The reply goes back to the page; nothing is stored."""
    return "\n".join((
        "| makeresults",
        '| eval facts="$tok_ai_brief$", stanza="default"',
        AI_CFG_RESOLVE,
        '| where mode="provider" AND provider!="none" AND provider!="" AND key_ok=1 AND len(coalesce(facts, ""))>40',
        AI_PROVIDER_ENDPOINT,
        "| eval ai_brief=" + brief,
        "| eval is_ping=0",
        "| derekaiping",
        AI_TEXT_REPLY,
    ))

Q_DQ_AI_CFG_ROW = (r"""
| makeresults
| eval stanza="default", mode="off", provider="none", model="none", endpoint="none", api_key="none", inbox_index="_internal", inbox_sourcetype="derek_health_ai_unconfigured", updated_by="system", updated_at="0", note="seed", _seed=1
| inputlookup append=true dq_agent_ai_config
| eval stanza=coalesce(stanza, "default")
| eval _seed=coalesce(_seed, 0)
""" + AI_KEY_OK + r"""
| eval rank=case(key_ok=1, 3, _seed=0, 2, 1=1, 1)
| sort 0 -rank
| dedup stanza
| where stanza="default"
| head 1
""" + AI_CFG_DEFAULTS + r"""
| eval inbox_index=coalesce(inbox_index, "_internal")
| eval inbox_sourcetype=coalesce(inbox_sourcetype, "derek_health_ai_unconfigured")
""").strip()

Q_DQ_AI_STATUS = Q_DQ_AI_CFG_ROW + r"""
| lookup dq_agent_ai_providers provider OUTPUT provider_label, default_endpoint, notes
| eval endpoint=if(endpoint="none" OR endpoint="", coalesce(default_endpoint, "none"), endpoint)
""" + AI_SETUP_FLAGS + "\n" + AI_SETUP_STATE + r"""
| eval status_color=ai_status
| eval _color_rank=case(ai_status="FAILED", 1, ai_status="READY", 3, 1=1, 3)
| table setup_reason, ai_status, status_color, mode, provider, provider_label, model, key_state, endpoint, inbox_index, inbox_sourcetype, notes, _color_rank
"""


# Writes a pending ASK row only after the ASK tile is clicked. Page load is a no-op.
# Each reply is also appended to dq_agent_ai_suggestions (KV Store), which keeps every
# reply and survives app updates. dq_agent_ai_requests keeps only the latest per finding.
Q_DQ_AI_ASK_WRITE = r"""
| makeresults
| eval ask="$tok_ai_ask$", cell="$tok_cell$", finding_id="$tok_finding_id$", entity="$tok_entity$", issue="$tok_issue$", ai_brief="$tok_ai_brief$", stanza="default"
""" + AI_CFG_RESOLVE + r"""
| where match(ask, "^(ask|retry)") AND finding_id!="none" AND finding_id!="" AND finding_id!="placeholder" AND mode="provider" AND provider!="none" AND provider!="" AND key_ok=1
| lookup dq_agent_ai_requests finding_id OUTPUT status AS prev_status, requested_at AS prev_at
| eval prev_age=coalesce(now()-strptime(coalesce(tostring(prev_at), ""), "%Y-%m-%d %H:%M:%S"), 99999)
| where NOT (prev_status="replied" AND prev_age<3600 AND cell!="fix")
""" + AI_PROVIDER_ENDPOINT + r"""
| eval actor="human_dashboard", requested_at=strftime(now(), "%Y-%m-%d %H:%M:%S")
| eval entity=if(entity="" OR isnull(entity), "none", entity)
| eval issue=if(issue="" OR isnull(issue), "none", issue)
| eval ai_brief=if(isnull(ai_brief) OR len(ai_brief)<60, "Role: Derek+ Health Agent. Diagnose this Splunk health finding and propose a fix. A human must approve any change. Issue: ".issue.". Entity: ".entity.". Reply in under 400 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and include a root cause, a confidence, and numbered admin steps. Then end with exactly three lines and nothing after them. SAMPLE_CHECK: pass or fail, then a short reason. FIX_CHECK: pass or fail, then a short reason. SUPPORT_TICKET: yes or no, then a short reason. Do not request secrets or HEC token values.", ai_brief)
""".rstrip() + RECUR_HISTORY + r"""
| eval ai_brief=if(recurring="RECURRING", ai_brief." This problem is recurring. An AI suggestion for it was first saved at ".coalesce(first_suggested_at, "an earlier date").". Most recent earlier suggestion, from ".coalesce(previous_at, "an earlier date").": ".substr(coalesce(previous_suggestion, "none"), 1, 1500)." Say why that fix may not have held and what to do differently.", ai_brief)
""".rstrip() + DECISION_STATUS + r"""
| eval ai_brief=if(reopened=1, ai_brief." A person recorded the decision ".coalesce(rec_decision, "none")." on this problem at ".coalesce(rec_decided_at, "an earlier date")." and it is still happening.", ai_brief)
| eval recurring=if(reopened=1, "RECURRING", recurring)
| eval is_ping=0
| derekaiping
| eval status=if(ai_result="replied", "replied", "failed")
| eval note=if(ai_result="replied", "ask_ai_provider", "ask failed".if(coalesce(ai_http, "")!="", " (HTTP ".ai_http.")", "").": ".if(coalesce(ai_error, "")="", "no reply", ai_error))
| eval reply=if(ai_result="replied", ai_reply, "none")
| table finding_id, entity, issue, provider, model, endpoint, status, actor, requested_at, note, ai_brief, reply, recurring, first_suggested_at, earlier_suggestions, previous_suggestion
| appendpipe [
    | where status="replied"
    | eval suggested_at=requested_at, suggestion=reply
    | table suggested_at, finding_id, entity, issue, provider, model, actor, suggestion, recurring, first_suggested_at, earlier_suggestions, previous_suggestion
    | outputlookup append=true override_if_empty=false dq_agent_ai_suggestions
    | where 1=0
]
| appendpipe [
    | inputlookup append=true dq_agent_ai_requests
    | stats latest(entity) as entity, latest(issue) as issue, latest(provider) as provider, latest(model) as model, latest(endpoint) as endpoint, latest(status) as status, latest(actor) as actor, latest(requested_at) as requested_at, latest(note) as note, latest(ai_brief) as ai_brief, latest(reply) as reply by finding_id
    | outputlookup dq_agent_ai_requests
]
| where finding_id="$tok_finding_id$"
| eval _color_rank=if(status="replied", 3, 1)
| table requested_at, finding_id, provider, status, _color_rank
"""

# A support ticket is drafted only when the person clicks Generate. The reply is
# returned to the page and is not written over the suggested fix.
Q_DQ_AI_TICKET = r"""
| makeresults
| eval ask="$tok_ai_ask$", finding_id="$tok_finding_id$", entity="$tok_entity$", issue="$tok_issue$", facts="$tok_ai_brief$", stanza="default"
""" + AI_CFG_RESOLVE + r"""
| where ask="ask" AND finding_id!="none" AND finding_id!="" AND finding_id!="placeholder" AND mode="provider" AND provider!="none" AND provider!="" AND key_ok=1
""" + AI_PROVIDER_ENDPOINT + r"""
| eval ai_brief="Write a Splunk Support ticket a person can copy and paste. Use only the facts below. Do not invent counts, dates, host names, or searches. If a number or date is not in the facts, write not measured. Do not include secrets, certificates, or HEC token values. Reply with only the markdown below, and put each heading on its own line. For Estate evidence and Measured effect, fill the parentheses with the collection method, the date, and the count. Under Estate evidence, include one sample search when the facts contain a check search; otherwise write No sample search applies. Facts: "+facts+". Ticket: ## Subject. ## Environment. ## Summary. ## Estate evidence (how it was collected, date, count). ## Measured effect (what was measured, time window, how many items). ## Documentation we relied on. ## Questions for Splunk. ## Impact. ## What we have not verified."
| eval is_ping=0
| derekaiping
| eval ticket=if(ai_result="replied", ai_reply, "none")
| eval ticket_error=if(ai_result="replied", "none", coalesce(ai_error, "no reply"))
| fields - api_key
| table ticket, ticket_error
"""

Q_DQ_AI_LIST_BUTTON = r"""
| makeresults
| eval _pressed=if("$tok_ai_list$"="show", 1, 0)
| eval button_label=if(_pressed=1, "HIDE AI SUGGESTIONS", "LIST AI SUGGESTIONS")
| eval _click_action=if(_pressed=1, "hide", "show")
| table button_label, _click_action, _pressed
"""

# Returns nothing until LIST is clicked, so the panel stays hidden.
Q_DQ_AI_LIST = r"""
| inputlookup dq_agent_ai_suggestions
| lookup dq_agent_approvals finding_id OUTPUT decision AS rec_decision
| eval decision=case(rec_decision="approve", "approved", rec_decision="dismiss", "dismissed", 1=1, "open")
| eval recurring=coalesce(recurring, "no"), from_ai=provider." / ".model
| sort 0 -suggested_at
| table suggested_at, entity, issue, suggestion, recurring, first_suggested_at, from_ai, decision
| appendpipe [
    | stats count
    | where count=0
    | eval suggestion="No AI suggestions saved yet. Select a row in the work queue to get one."
    | fields - count
]
| eval _color_rank=3
| where "$tok_ai_list$"="show"
"""

Q_DQ_AI_SAVE_BUTTON = r"""
| makeresults
| eval p=replace(lower("$tok_cfg_provider$"), "[^a-z]", ""), m=replace("$tok_cfg_model$", "[^A-Za-z0-9._-]", ""), k=len(replace("$tok_cfg_key$", "[^A-Za-z0-9._/=+-]", ""))
| eval _click_action="save|".p."|".m."|".tostring(k)
| eval _pressed=if("$tok_cfg_save$"=_click_action, 1, 0)
| eval button_label=if(_pressed=1, "SAVED", "SAVE")
| table button_label, _click_action, _pressed
"""

Q_DQ_AI_MODELS = r"""
| inputlookup dq_agent_ai_models
| eval p=replace(lower("$tok_cfg_provider$"), "[^a-z]", "")
| eval p=if(p="" OR isnull(p), "none", p)
| where provider=p
| eval label=coalesce(model_label, model), value=model
| table label, value
| sort label
"""

# Writes only after SAVE is clicked. Empty page-load skips outputlookup.
# The key itself never reaches this search: bin/healthdash.py stores it in the
# credential store (storage/passwords) and passes only its length in the
# tok_cfg_save latch. The KV row records api_key="stored" (or "none") and key_len.
# Leave the key field blank to keep the stored key. A plaintext key left in KV by
# an older version is replaced with "none", so the person enters it again.
Q_DQ_AI_SAVE_CONFIG = r"""
| makeresults
""" + AI_SAVE_LATCH + r"""
| eval stanza="default", _key="default"
| lookup dq_agent_ai_config stanza OUTPUT inbox_index AS prev_inbox, inbox_sourcetype AS prev_st, endpoint AS prev_endpoint, api_key AS prev_key
""" + AI_FORM_CHOICE + r"""
| lookup dq_agent_ai_config stanza OUTPUT key_len AS prev_len
| eval api_key=case(provider="none", "none", key_len>0, "stored", prev_key="stored", "stored", 1=1, "none")
| eval key_len=case(api_key="none", 0, key_len>0, key_len, 1=1, coalesce(prev_len, 0))
| where save=want
| eval mode=if(provider="none", "off", "provider")
| lookup dq_agent_ai_providers provider OUTPUT default_endpoint
| eval endpoint=coalesce(default_endpoint, prev_endpoint, "none")
""" + AI_ANTHROPIC_FIX + r"""
| eval inbox_index=coalesce(prev_inbox, "main")
| eval inbox_sourcetype=coalesce(prev_st, "derek_health_ai")
| eval updated_by="human_dashboard", updated_at=strftime(now(), "%Y-%m-%d %H:%M:%S"), note="ui_config"
| table _key, stanza, mode, provider, model, endpoint, api_key, key_len, inbox_index, inbox_sourcetype, updated_by, updated_at, note
| appendpipe [
    | inputlookup append=true dq_agent_ai_config
    | stats latest(mode) as mode, latest(provider) as provider, latest(model) as model, latest(endpoint) as endpoint, latest(api_key) as api_key, latest(key_len) as key_len, latest(inbox_index) as inbox_index, latest(inbox_sourcetype) as inbox_sourcetype, latest(updated_by) as updated_by, latest(updated_at) as updated_at, latest(note) as note by stanza
    | eval _key=stanza
    | outputlookup dq_agent_ai_config
]
| where stanza="default"
| eval key_state=if(api_key="stored", "SET", "MISSING")
| eval _color_rank=3
| table updated_at, provider, model, key_state, mode, _color_rank
"""

# After SAVE, sends one short ping straight to the provider with the derekaiping
# command (Python, runs on the search head) and records PASS/FAIL in dq_agent_ai_requests.
Q_DQ_AI_CONN_WRITE = r"""
| makeresults
""" + AI_SAVE_LATCH + r"""
| eval stanza="default"
| lookup dq_agent_ai_config stanza OUTPUT api_key AS prev_key, endpoint AS prev_endpoint
""" + AI_FORM_CHOICE + r"""
| eval api_key=if(provider="none", "none", coalesce(prev_key, "none"))
| lookup dq_agent_ai_providers provider OUTPUT default_endpoint
| eval endpoint=coalesce(default_endpoint, prev_endpoint, "none")
""" + AI_ANTHROPIC_FIX + r"""
| eval key_ok=if(api_key="stored", 1, 0)
| eval model_ok=if(model!="none" AND model!="", 1, 0)
| eval endpoint_ok=if(match(lower(coalesce(endpoint, "")), "^https://[a-z0-9]"), 1, 0)
| where save=want AND provider!="none" AND key_ok=1 AND model_ok=1 AND endpoint_ok=1
| eval finding_id="connection_test", entity="ai_setup", issue="connection_test", actor="human_dashboard"
| eval requested_at=strftime(now(), "%Y-%m-%d %H:%M:%S")
| eval ai_brief="Connection test. Reply with the single word PONG."
| eval is_ping=1
| derekaiping
| eval status=if(ai_result="replied", "replied", "failed")
| eval note=if(ai_result="replied", "connection_test ok", "connection_test failed: ".coalesce(ai_error, "no reply"))
| eval reply=if(ai_result="replied", ai_reply, "none")
| table finding_id, entity, issue, provider, model, endpoint, status, actor, requested_at, note, ai_brief, reply
| appendpipe [
    | inputlookup append=true dq_agent_ai_requests
    | stats latest(entity) as entity, latest(issue) as issue, latest(provider) as provider, latest(model) as model, latest(endpoint) as endpoint, latest(status) as status, latest(actor) as actor, latest(requested_at) as requested_at, latest(note) as note, latest(ai_brief) as ai_brief, latest(reply) as reply by finding_id
    | outputlookup dq_agent_ai_requests
]
| where finding_id="connection_test"
| eval _color_rank=if(status="replied", 3, 1)
| table requested_at, finding_id, provider, status, _color_rank
"""

Q_DQ_AI_CONN_TEST = Q_DQ_AI_CFG_ROW + r"""
| lookup dq_agent_ai_providers provider OUTPUT provider_label, default_endpoint, notes
| eval endpoint=if(endpoint="none" OR endpoint="", coalesce(default_endpoint, "none"), endpoint)
""" + AI_ANTHROPIC_FIX + "\n" + AI_SETUP_FLAGS + r"""
| eval endpoint_https=if(match(lower(coalesce(endpoint, "")), "^https://[a-z0-9]"), 1, 0)
| eval key_shape=if(api_key="stored", "ok", "bad")
""" + AI_SETUP_STATE + r"""
| fields - api_key
| eval finding_id="connection_test"
| lookup dq_agent_ai_requests finding_id OUTPUT status AS ping_status, requested_at AS ping_at, note AS ping_note, provider AS ping_provider
| eval ping_match=if(coalesce(ping_provider, "") = provider, 1, 0)
| eval conn_status=case(
    ai_status="LOCAL", "SKIP",
    ai_status="FAILED", "FAIL",
    key_shape!="ok", "FAIL",
    endpoint_https!=1, "FAIL",
    ping_match=1 AND ping_status="replied", "PASS",
    ping_match=1 AND (ping_status="failed" OR ping_status="error"), "FAIL",
    1=1, "TESTING")
| eval conn_reason=case(
    conn_status="SKIP", "No provider is set. Connection test was not run.",
    ai_status="FAILED", setup_reason,
    key_shape!="ok", "Connection test failed: API key is missing or too short. Enter a key and click SAVE.",
    endpoint_https!=1, "Connection test failed: endpoint is not HTTPS. Set default_endpoint to an https URL in the provider catalog, then SAVE.",
    conn_status="PASS" AND provider="anthropic", "Connection test passed at ".ping_at.". Anthropic Messages API (https://api.anthropic.com/v1/messages) replied from this search head.",
    conn_status="PASS", "Connection test passed at ".ping_at.". ".coalesce(provider_label, provider)." replied from this search head.",
    conn_status="FAIL", coalesce(ping_note, "Connection test failed.")." Fix it, then click SAVE to test again.",
    1=1, "No connection test has run for this provider yet. Click SAVE to test.")
| eval tile_status=case(conn_status="SKIP", "LOCAL", conn_status="FAIL", "FAILED", 1=1, conn_status)
| eval status_color=ai_status
| eval _color_rank=case(conn_status="FAIL" OR ai_status="FAILED", 1, conn_status="TESTING", 2, 1=1, 3)
| table setup_reason, ai_status, conn_status, conn_reason, tile_status, status_color, mode, provider, provider_label, model, key_state, endpoint, inbox_index, inbox_sourcetype, notes, _color_rank
"""

Q_DQ_AI_QUEUE = r"""
| inputlookup dq_agent_ai_requests
| where NOT (finding_id="placeholder" AND status="none")
| eval _color_rank=case(status="pending", 2, 1=1, 3)
| table requested_at, finding_id, entity, issue, provider, model, status, actor, note, _color_rank
| sort 0 -requested_at
"""

Q_DQ_AI_ASK_STATUS = r"""
| makeresults
| eval finding_id="$tok_finding_id$", ask="$tok_ai_ask$", stanza="default"
| lookup dq_agent_ai_config stanza OUTPUT mode, provider, model, api_key, endpoint, updated_at
| eval _updated=coalesce(tostring(updated_at), "0")
| eval used_ui=if(_updated="0" OR _updated="", 0, 1)
| eval mode=if(used_ui=0, "`exec_health_ai_mode`", coalesce(mode, "off"))
| eval provider=if(used_ui=0, "`exec_health_ai_provider`", coalesce(provider, "none"))
| eval model=if(used_ui=0, "`exec_health_ai_model`", coalesce(model, "none"))
""" + AI_KEY_OK + r"""
| eval picked=if(finding_id!="none" AND finding_id!="" AND finding_id!="placeholder", 1, 0)
| eval configured=if(mode="provider" AND provider!="none" AND provider!="" AND key_ok=1 AND isnotnull(model) AND model!="none" AND model!="", 1, 0)
| lookup dq_agent_ai_requests finding_id OUTPUT status AS req_status, requested_at, provider AS req_provider, note AS req_note
| eval wait_sec=now()-strptime(coalesce(tostring(requested_at), ""), "%Y-%m-%d %H:%M:%S")
| eval wait_min=if(isnotnull(wait_sec), round(wait_sec/60, 0), null())
| eval ask_state=case(
    picked=0, "IDLE",
    mode!="provider", "IDLE",
    match(ask, "^(ask|retry)") AND configured=0, "FAILED",
    req_status="failed" OR req_status="error", "FAILED",
    req_status="done" OR req_status="replied", "REPLIED",
    req_status="pending" AND wait_min>=15, "STALLED",
    req_status="pending", "WAITING",
    match(ask, "^(ask|retry)") AND configured=1 AND (isnull(req_status) OR req_status="" OR req_status="none"), "WAITING",
    1=1, "IDLE")
| eval ask_message=case(
    ask_state="IDLE" AND picked=0, "Select a row in the work queue. The AI suggested fix fills in automatically.",
    ask_state="IDLE" AND mode!="provider", "AI provider is off, so the playbook fix above is the suggestion. Open AI provider setup and SAVE a provider to get an AI suggested fix automatically.",
    ask_state="IDLE", "No AI request yet for this suggestion.",
    ask_state="FAILED" AND configured=0, "ASK failed: AI provider is not ready. Open AI provider setup and SAVE provider, model, and key.",
    ask_state="FAILED", "ASK failed: ".coalesce(req_note, "the provider returned an error."),
    ask_state="WAITING", "Asking ".coalesce(req_provider, provider, "the provider")+" for a suggested fix...",
    ask_state="STALLED", "Still waiting after ".tostring(wait_min)." minutes. Click the Fix cell in the row to ask again.",
    ask_state="REPLIED", "Provider replied. See the replies table below.",
    1=1, "ASK status unknown.")
| eval _color_rank=case(ask_state="FAILED" OR ask_state="STALLED", 1, ask_state="WAITING", 2, ask_state="REPLIED", 3, 1=1, 3)
| table ask_state, ask_message, _color_rank
"""

Q_DQ_AI_REPLIES = r"""
| makeresults
| eval _gate="$tok_ai_ask$", finding_id="$tok_finding_id$"
| eval picked=if(finding_id!="none" AND finding_id!="" AND finding_id!="placeholder", 1, 0)
| lookup dq_agent_ai_requests finding_id OUTPUT status AS req_status, requested_at, provider, model, reply, note AS req_note
""".rstrip() + RECUR_HISTORY + r"""
""".rstrip() + DECISION_STATUS + r"""
| eval recurring=if(reopened=1, "RECURRING", recurring)
| eval earlier_ai_suggestion=coalesce(previous_at.": ".previous_suggestion, "none")
| eval ai_suggested_fix=case(
    picked=0, "Select a row in the work queue. The AI suggested fix fills in here automatically.",
    req_status="replied", reply,
    req_status="failed", "The AI could not answer: ".coalesce(req_note, "provider error").". Use the playbook fix above, or click the Fix cell in the row to ask again.",
    1=1, "Asking the AI provider for a suggested fix... If no provider is set, use the playbook fix above.")
| eval from_ai=if(req_status="replied", provider." / ".model, "none")
| eval _color_rank=case(req_status="replied", 3, req_status="failed", 1, 1=1, 2)
| table ai_suggested_fix, recurring, earlier_ai_suggestion, first_suggested_at, from_ai, requested_at, _color_rank
"""


def data_quality_agent() -> dict:
    findings_table = table(
        "WORK QUEUE — click a row to select it; Approve / Dismiss in the row records the decision; Fix asks the AI again",
        "ds_dq_queue",
        count=20,
    )
    findings_table["showLastUpdated"] = False
    findings_table["eventHandlers"] = [
        {
            "type": "drilldown.setToken",
            "options": {
                "tokens": [
                    {"token": "tok_finding_id", "key": "row._finding_id.value"},
                    {"token": "tok_entity", "key": "row.entity.value"},
                    {"token": "tok_issue", "key": "row.issue.value"},
                    {"token": "tok_ai_brief", "key": "row._ai_brief.value"},
                    {"token": "tok_ai_ask", "key": "row._ai_auto.value"},
                    {"token": "tok_row_status", "key": "row.status.value"},
                    {"token": "tok_cell", "key": "name"},
                ]
            },
        }
    ]
    findings_table["options"]["headerVisibility"] = "fixed"
    column_formats(findings_table, {
        "severity": {"width": 90, "align": "center"},
        "issue": {"width": 240},
        "entity": {"width": 130},
        "fix": {"width": 270},
        "recurring": {"width": 100, "align": "center"},
        "confidence": {"width": 80, "align": "center"},
        "status": {"width": 90, "align": "center"},
        "approve": {"width": 80, "align": "center"},
        "dismiss": {"width": 80, "align": "center"},
    })
    suggestion_table = table(
        "SELECTED SUGGESTION — why it fired and what to do",
        "ds_dq_selected",
        count=3,
    )
    suggestion_table.pop("eventHandlers", None)
    suggestion_table["showLastUpdated"] = False
    recorded_table = table("RECORDED DECISION", "ds_dq_recorded", count=3)
    recorded_table.pop("eventHandlers", None)
    recorded_table["showLastUpdated"] = False
    brief_table = table("OPTIONAL — briefing to paste into Splunk AI Assistant", "ds_dq_brief", count=1)
    brief_table.pop("eventHandlers", None)
    replies_table = table("AI SUGGESTED FIX — fills in when you select a row", "ds_dq_ai_replies", count=1)
    replies_table.pop("eventHandlers", None)
    replies_table["showLastUpdated"] = False
    column_formats(replies_table, {
        "ai_suggested_fix": {"width": 430},
        "recurring": {"width": 100, "align": "center"},
        "earlier_ai_suggestion": {"width": 310},
        "first_suggested_at": {"width": 120},
        "from_ai": {"width": 100},
        "requested_at": {"width": 100},
    })
    ask_msg_table = table("ASK RESULT — waiting or failed", "ds_dq_ai_ask_status", count=1)
    ask_msg_table.pop("eventHandlers", None)
    ask_msg_table["showLastUpdated"] = False
    sample_table = table("SAMPLE CONFIG — replace anything in angle brackets; nothing is applied", "ds_dq_config_sample", count=20)
    sample_table.pop("eventHandlers", None)
    sample_table["showLastUpdated"] = False
    column_formats(sample_table, {"part": {"width": 160}, "text": {"width": 1000}})
    ai_list_table = table("ALL AI SUGGESTIONS — newest first", "ds_dq_ai_list", count=10)
    ai_list_table.pop("eventHandlers", None)
    ai_list_table["hideWhenNoData"] = True
    column_formats(ai_list_table, {
        "suggested_at": {"width": 130},
        "entity": {"width": 110},
        "issue": {"width": 150},
        "suggestion": {"width": 340},
        "recurring": {"width": 100, "align": "center"},
        "first_suggested_at": {"width": 130},
        "from_ai": {"width": 120},
        "decision": {"width": 80, "align": "center"},
    })
    return {
        "title": "Derek+ Data Quality Agent",
        "description": "Click Approve or Dismiss in a queue row to record the decision. Search does not open.",
        "defaults": defaults(),
        "inputs": {
            "input_global_trp": timerange("-24h@h,now"),
            "input_ask": {
                "type": "input.text",
                "title": "Filter (try hec, cpu, silent, or all)",
                "options": {"token": "tok_ask", "defaultValue": "all"},
            },
            "input_finding": {
                "type": "input.text",
                "title": "Selected suggestion (click a queue row)",
                "options": {"token": "tok_finding_id", "defaultValue": "none"},
            },
            "input_ai_ask": {
                "type": "input.text",
                "title": "Ask latch (set by ASK)",
                "options": {"token": "tok_ai_ask", "defaultValue": "review"},
            },
            "input_ai_list": {
                "type": "input.text",
                "title": "List latch (set by LIST AI SUGGESTIONS)",
                "options": {"token": "tok_ai_list", "defaultValue": "hide"},
            },
            "input_cell": {
                "type": "input.text",
                "title": "Clicked column (set by clicking a queue row)",
                "options": {"token": "tok_cell", "defaultValue": "none"},
            },
            "input_row_status": {
                "type": "input.text",
                "title": "Selected row status",
                "options": {"token": "tok_row_status", "defaultValue": "none"},
            },
            "input_entity": {
                "type": "input.text",
                "title": "Selected entity",
                "options": {"token": "tok_entity", "defaultValue": "none"},
            },
            "input_issue": {
                "type": "input.text",
                "title": "Selected issue",
                "options": {"token": "tok_issue", "defaultValue": "none"},
            },
            "input_ai_brief": {
                "type": "input.text",
                "title": "Selected briefing",
                "options": {"token": "tok_ai_brief", "defaultValue": "none"},
            },
        },
        "dataSources": {
            "ds_dq_findings": ds("Agent cycle findings", Q_DQ_AGENT_FINDINGS, "-24h", "now", refresh=None),
            "ds_dq_asked": chain("Asked findings", "ds_dq_findings", Q_DQ_AGENT_ASK),
            "ds_dq_queue": chain("Work queue", "ds_dq_asked", Q_DQ_QUEUE_VIEW),
            "ds_dq_status": chain("Agent status", "ds_dq_asked", Q_DQ_AGENT_STATUS),
            "ds_dq_config_sample": chain("Sample config", "ds_dq_asked", Q_DQ_CONFIG_SAMPLE),
            "ds_dq_selected": chain("Selected suggestion", "ds_dq_asked", Q_DQ_SUGGESTION),
            "ds_dq_brief": chain(
                "AI briefing",
                "ds_dq_asked",
                """
| where finding_id="$tok_finding_id$" AND "$tok_finding_id$"!="none"
| table ai_brief
""".strip(),
            ),
            "ds_dq_save": ds("Write agent decision", Q_DQ_SAVE_DECISION, "0", "now", refresh=None),
            "ds_dq_recorded": chain("Recorded decision", "ds_dq_save", "| where 1=0\n| append [\n" + Q_DQ_RECORDED_READ.strip() + "\n]"),
            "ds_dq_ai_status": ds("AI provider status", Q_DQ_AI_CONN_TEST, "0", "now", refresh=None),
            "ds_dq_ai_write": ds("Write ASK request", Q_DQ_AI_ASK_WRITE, "0", "now", refresh=None),
            "ds_dq_ai_ask_status": chain("ASK wait or fail", "ds_dq_ai_write", "| where 1=0\n| append [\n" + Q_DQ_AI_ASK_STATUS.strip() + "\n]"),
            "ds_dq_ai_replies": chain("AI suggested fix", "ds_dq_ai_write", "| where 1=0\n| append [\n" + Q_DQ_AI_REPLIES.strip() + "\n]"),
            "ds_dq_ai_list_button": ds("List suggestions control", Q_DQ_AI_LIST_BUTTON, "0", "now", refresh=None),
            "ds_dq_ai_list": chain("All AI suggestions", "ds_dq_ai_write", "| where 1=0\n| append [\n" + Q_DQ_AI_LIST.strip() + "\n]"),
        },
        "visualizations": {
            "viz_header": md(
                "# Derek+ Data Quality Agent\n"
                "**Click a row** and the AI asks your saved provider for a suggested fix automatically. "
                "Read the playbook fix and the AI suggested fix, then **click Approve or Dismiss in that row** to record the decision. "
                "Search does not open. The agent never changes Splunk by itself."
            ),
            "viz_status": single_status("Queue health", "ds_dq_status", "agent_status", "issues"),
            "viz_count": single_number("Open suggestions", "ds_dq_status", "issues", "", spark=None, precision=0),
            "viz_ai_status": {
                **single_status("AI setup (click to open)", "ds_dq_ai_status", "tile_status", "tile_status"),
                "eventHandlers": [
                    {
                        "type": "drilldown.linkToDashboard",
                        "options": {
                            "app": "splunk_exec_health",
                            "dashboard": "ai_provider_setup",
                            "newTab": False,
                        },
                    }
                ],
            },
            "viz_findings": findings_table,
            "viz_selected": suggestion_table,
            "viz_recorded": recorded_table,
            "viz_brief": brief_table,
            "viz_ai_ask_state": single_status("ASK status", "ds_dq_ai_ask_status", "ask_state", "ask_state"),
            "viz_ai_ask_msg": ask_msg_table,
            "viz_ai_replies": replies_table,
            "viz_config_sample": sample_table,
            "viz_ai_list_button": decision_button("", "ds_dq_ai_list_button", token="tok_ai_list", fill=BLUE),
            "viz_ai_list": ai_list_table,
            "viz_footer": md(
                "Approve or Dismiss only records a decision. UF, HEC, and index repairs stay runbooks."
                "Selecting a row asks the saved provider automatically; click the **Fix** cell in a row to ask again. Search does not open. "
                "Every reply is saved; **LIST AI SUGGESTIONS** shows them all. "
                "**RECURRING** means an AI suggestion for the same issue and entity was saved at least 24 hours ago; "
                "the earlier suggestion is shown with the new one and sent to the provider. "
                "A decision closes a problem for 24 hours; one still happening after that reopens for a new decision. "
                "Sample configs are templates to adapt by hand; the app never applies them. "
                "The API key stays in the AI provider lookup — never in this queue table."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 90),
                block("viz_status", 0, 90, 400, 130),
                block("viz_count", 400, 90, 400, 130),
                block("viz_ai_status", 800, 90, 400, 130),
                block("viz_findings", 0, 220, 1200, 300),
                block("viz_selected", 0, 520, 1200, 220),
                block("viz_ai_replies", 0, 740, 1200, 170),
                block("viz_config_sample", 0, 910, 1200, 380),
                block("viz_ai_ask_state", 0, 1290, 280, 130),
                block("viz_ai_ask_msg", 280, 1290, 920, 130),
                block("viz_recorded", 0, 1420, 1200, 130),
                block("viz_brief", 0, 1550, 1200, 130),
                block("viz_footer", 0, 1680, 1200, 80),
                block("viz_ai_list_button", 0, 1760, 400, 90),
                block("viz_ai_list", 0, 1850, 1200, 460),
            ],
            extra_inputs=[
                "input_ask",
            ],
        ),
    }


def ai_provider_setup() -> dict:
    saved_table = table("Saved settings (key is stored, not displayed)", "ds_ai_saved", count=5)
    saved_table.pop("eventHandlers", None)
    reason_table = table("Why this status", "ds_ai_reason", count=1)
    reason_table.pop("eventHandlers", None)
    reason_table["showLastUpdated"] = False
    conn_reason_table = table("Why this connection result", "ds_ai_conn_reason", count=1)
    conn_reason_table.pop("eventHandlers", None)
    conn_reason_table["showLastUpdated"] = False
    providers_table = table("Supported providers", "ds_ai_providers", count=10)
    providers_table.pop("eventHandlers", None)
    return {
        "title": "AI provider setup",
        "description": "Set provider, model, and key, then click SAVE. Search does not open.",
        "defaults": {},
        "inputs": {
            "input_cfg_provider": {
                "type": "input.dropdown",
                "title": "AI provider",
                "options": {
                    "token": "tok_cfg_provider",
                    "defaultValue": "none",
                    "items": [
                        {"label": "None — local briefing only", "value": "none"},
                        {"label": "OpenAI", "value": "openai"},
                        {"label": "Cisco AI Defense", "value": "cisco"},
                        {"label": "Azure OpenAI", "value": "azure"},
                        {"label": "Anthropic", "value": "anthropic"},
                        {"label": "Custom OpenAI-compatible", "value": "custom"},
                    ],
                },
            },
            "input_cfg_model": {
                "type": "input.dropdown",
                "title": "Model",
                "options": {
                    "token": "tok_cfg_model",
                    "defaultValue": "none",
                    "selectFirstSearchResult": True,
                    "items": model_dropdown_items(),
                },
                "dataSources": {"primary": "ds_ai_models"},
            },
            "input_cfg_key": {
                "type": "input.text",
                "title": "API key",
                "options": {"token": "tok_cfg_key", "defaultValue": ""},
            },
            "input_cfg_save": {
                "type": "input.text",
                "title": "Save latch (set by SAVE)",
                "options": {"token": "tok_cfg_save", "defaultValue": "review"},
            },
        },
        "dataSources": {
            "ds_ai_current": chain(
                "Saved AI config",
                "ds_ai_conn_write",
                "| where 1=0\n| append [\n" + Q_DQ_AI_CONN_TEST.strip() + '\n| eval _gate="$tok_cfg_save$"\n]',
            ),
            "ds_ai_reason": chain(
                "Setup reason",
                "ds_ai_current",
                "| table setup_reason, ai_status, _color_rank",
            ),
            "ds_ai_conn_reason": chain(
                "Connection test reason",
                "ds_ai_current",
                "| table conn_reason, conn_status, _color_rank",
            ),
            "ds_ai_saved": chain(
                "Saved settings view",
                "ds_ai_current",
                "| table mode, provider, provider_label, model, key_state, endpoint, inbox_index, inbox_sourcetype, notes, _color_rank",
            ),
            "ds_ai_providers": ds(
                "Provider catalog",
                "| inputlookup dq_agent_ai_providers | eval _color_rank=3 | table provider, provider_label, default_endpoint, notes, _color_rank",
                "0",
                "now",
                refresh=None,
            ),
            "ds_ai_models": ds("Models for selected provider", Q_DQ_AI_MODELS, "0", "now", refresh=None),
            "ds_ai_save": ds("Save control", Q_DQ_AI_SAVE_BUTTON, "0", "now", refresh=None),
            "ds_ai_write": ds("Write AI config", Q_DQ_AI_SAVE_CONFIG, "0", "now", refresh=None),
            "ds_ai_conn_write": chain("Connection test", "ds_ai_write", "| where 1=0\n| append [\n" + Q_DQ_AI_CONN_WRITE.strip() + "\n]"),
        },
        "visualizations": {
            "viz_header": md(
                "# AI provider setup\n"
                "Pick an **AI provider**, then a **model** from the dropdown, enter the **API key**, and click **SAVE**. "
                "That writes provider config to KV Store on this search head (`dq_agent_ai_config`) and runs a **connection test**. Search does not open. "
                "The key is never shown after save and **survives app updates**. Leave key blank to keep the value already stored."
            ),
            "viz_status": single_status("Setup status", "ds_ai_current", "ai_status", "status_color"),
            "viz_conn": single_status("Connection test", "ds_ai_current", "conn_status", "conn_status"),
            "viz_reason": reason_table,
            "viz_conn_reason": conn_reason_table,
            "viz_steps": md(
                "## After a READY save\n"
                "SAVE sends one short ping **straight from this search head** to the provider with the `derekaiping` command. "
                "**Anthropic** goes to `https://api.anthropic.com/v1/messages` with a Claude model. No gateway or webhook. "
                "**PASS** means the provider replied. **FAIL** has the provider's reason in **Connection test** (for example HTTP 401 means the key was rejected).\n"
                "1. Pick the provider and model, enter the key, click **SAVE**.\n"
                "2. Splunk Cloud must allow outbound HTTPS from the search head to the provider host. If the reason says it cannot reach the provider, ask Splunk Support to allow it.\n"
                "3. Open **Derek+ Data Quality Agent**, review a finding, click **ASK**.\n"
                "**FAILED** setup means provider, model, key, or endpoint is missing. "
                "Pick **None** and SAVE to turn the provider off."
            ),
            "viz_current": saved_table,
            "viz_providers": providers_table,
            "viz_save": decision_button("", "ds_ai_save", token="tok_cfg_save", fill=BTN_GREEN),
            "viz_footer": md(
                "SAVE stores the key in KV Store collection `dq_agent_ai_config` on this search head. "
                "App updates do not overwrite it. The install package does not ship a live API key. "
                "HEC token secrets and webhook URLs still do not belong in this app. The key is read only by the search that calls the provider."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 90),
                input_block("input_cfg_provider", 0, 90, 250, 95),
                input_block("input_cfg_model", 250, 90, 250, 95),
                input_block("input_cfg_key", 500, 90, 400, 95),
                block("viz_save", 900, 90, 300, 95),
                block("viz_status", 0, 185, 200, 140),
                block("viz_conn", 200, 185, 200, 140),
                block("viz_reason", 400, 185, 400, 140),
                block("viz_conn_reason", 800, 185, 400, 140),
                block("viz_steps", 0, 325, 1200, 150),
                block("viz_current", 0, 475, 1200, 180),
                block("viz_providers", 0, 655, 1200, 220),
                block("viz_footer", 0, 875, 1200, 80),
            ],
            include_time=False,
        ),
    }


APP_VERSION = "1.7.101"
APP_ID = "splunk_exec_health"
APP_LABEL = "Splunk IQ"


def about() -> dict:
    return {
        "title": "About",
        "description": f"About {APP_LABEL}",
        "defaults": {},
        "inputs": {},
        "dataSources": {},
        "visualizations": {
            "viz_header": md(
                f"# About {APP_LABEL}\n"
                "Executive traffic-light health for Splunk Cloud Platform and Splunk Enterprise. "
                "This page is the in-app About view; open **README** in the Help menu for setup and tuning."
            ),
            "viz_what": md(
                "## What this app does\n"
                f"**{APP_LABEL}** watches whether data is still arriving, not only whether servers ping.\n\n"
                "- **Ingestion vs baseline** — daily GB compared to a 7-day moving average, not a static GB cap\n"
                "- **Heartbeat vs data** — `_internal` phone-home versus last indexed event (`tstats`)\n"
                "- **HEC tokens** — rolling 1-hour throughput and silence detection\n"
                "- **SC4S / syslog** — events per source so a hung collector is visible\n"
                "- **Edge / Ingest Processors** — in vs out, filter efficiency, dropped or queued data\n"
                "- **Derek+ Data Quality Agent** — Observe health tiles and learned ingest bounds, Investigate (tools), Hypothesize (playbooks), Propose, then **Human Act**\n\n"
                "It is an executive overlay. It does **not** replace the Cloud Monitoring Console or Monitoring Console."
            ),
            "viz_identity": md(
                "## App identity\n"
                f"- **Display name:** {APP_LABEL}\n"
                f"- **App id:** `{APP_ID}`\n"
                f"- **Version:** {APP_VERSION}\n"
                "- **Author:** SplunkHealth\n"
                "- **License:** Apache License 2.0 (`LICENSE` in the app package)\n"
                "- **UI:** Dashboard Studio (dark theme)\n"
                "- **Platforms:** Splunk Cloud (Victoria and Classic) and Splunk Enterprise\n\n"
                "The folder name must stay `splunk_exec_health`. Splunk app ids cannot contain spaces or `+`."
            ),
            "viz_cloud": md(
                "## Splunk Cloud compatibility\n"
                "- Search-head app only (`targetWorkloads: _search_heads` in `app.manifest`)\n"
                "- No cluster-manager or search-head-cluster REST (those endpoints 403 on Cloud)\n"
                "- Instance health from the `_internal` health report (PeriodicHealthReporter); search-head load from `_introspection`\n"
                "- One Python search command, `bin/derekaiping.py` (standard library only), calls the AI provider directly from the search head. No modular inputs or indexes.conf. Splunk Cloud vetting may ask for review of the command\n"
                "- No MLTK dependency; baselining uses `streamstats` and built-in `predict`\n"
                "- Knowledge objects writable by `admin`, `power`, and `sc_admin`\n"
                "- The Data Quality Agent records a decision only after a human clicks APPROVE or DISMISS AI provider, model, and key are saved from the setup page to KV Store so the key survives app updates; SAVE also runs a direct connection test against the provider\n"
                "- Every AI reply is appended to KV Store collection `dq_agent_ai_suggestions` so the history survives app updates\n"
                "- `commands.conf` marks `outputlookup` not-risky in this app so the approvals lookup can be written from the dashboard\n\n"
                "Self-service Cloud install requires AppInspect **0 failures, 0 errors, 0 manual checks** "
                "(`private_app` / `private_victoria` / `private_classic`). Install as **sc_admin** via "
                "**Apps → Manage apps → Install app from file**."
            ),
            "viz_security": md(
                "## Security\n"
                "This app does **not** store SMTP passwords, Slack webhooks, API tokens, LLM keys, HEC token secrets, "
                "certificates, or other credentials. Map HEC token **names** only in `lookups/hec_token_map.csv`. "
                "Playbooks, approvals, and AI request lookups hold runbook text only. "
                "Optional AI providers are configured on **Configure → AI provider**. The API key is entered once on the setup page and stored in KV Store; it is never in the package."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 100),
                block("viz_what", 0, 100, 600, 380),
                block("viz_identity", 600, 100, 600, 380),
                block("viz_cloud", 0, 480, 600, 280),
                block("viz_security", 600, 480, 600, 280),
            ],
            include_time=False,
        ),
    }


def readme() -> dict:
    return {
        "title": "README",
        "description": f"How to use {APP_LABEL}",
        "defaults": {},
        "inputs": {},
        "dataSources": {},
        "visualizations": {
            "viz_header": md(
                f"# README — {APP_LABEL}\n"
                "How to read the dashboards, which indexes to grant, and how to tune macros and alerts. "
                "Open **About** for version, license, and Cloud packaging details."
            ),
            "viz_dashboards": md(
                "## Dashboards\n"
                f"- **{APP_LABEL}** — the summary page: overall GREEN / YELLOW / RED, a status per area that opens its dashboard, and the reasons behind each status\n"
                "- **Host Heartbeat & Instance Health** — last indexed data vs last `_internal` heartbeat; ingestion latency; 24-hour 2σ volume baseline; splunkd health by feature; CPU/memory; blocked queues\n"
                "- **HEC Token Performance** — events per token; ALERT if a ~100 eps token sits at 0 for 5 minutes\n"
                "- **SC4S Syslog & Edge/Ingest Processors** — syslog sources, Edge in vs out, filter efficiency\n"
                "- **Data Topology** — sources → Windows UF / Linux UF / HF / Other TCP:port / Other UDP:port → index; click a source for latest event, totals, 24h trend, and 2σ drop/burst outliers\n"
                "- **Derek+ Data Quality Agent** — agentic loop over health tiles and learned ingest bounds; a human must APPROVE or DISMISS\n"
                "- **AI provider setup** — Configure → AI provider: provider, model dropdown, and key, then SAVE (runs a connection test; key persists in KV Store across app updates)\n\n"
                "**GREEN** = within baseline · **YELLOW** = watch · **RED** = action required."
            ),
            "viz_heartbeat": md(
                "## Heartbeat vs data\n"
                "- **OK** — recent indexed data\n"
                "- **DELAYED** — data older than 15 minutes\n"
                "- **DATA SILENT** — `_internal` heartbeat is fresh, indexed data is not\n"
                "- **HEARTBEAT ONLY** — heartbeat exists, no indexed data in range\n"
                "- **HOST DOWN** — neither heartbeat nor data\n\n"
                "DATA SILENT is the failure this app is built to catch: the forwarder is up, the pipeline is not."
            ),
            "viz_indexes": md(
                "## Indexes and role access\n"
                "Grant the viewing role search on:\n\n"
                "- `_internal` — heartbeats, license usage, health report, HEC request errors\n"
                "- `_introspection` — CPU / memory, per-token HEC metrics\n"
                "- `_metrics` — Edge Processor (optional)\n"
                "- Customer event indexes used in `exec_health_idx` (default `*`)\n\n"
                "On Splunk Cloud, `sc_admin` already has the internal indexes. Narrow `exec_health_idx` and "
                "`exec_health_sc4s_idx` if `index=*` is too wide for your workload limits."
            ),
            "viz_macros": md(
                "## Macros (Settings → Search macros)\n"
                "- `exec_health_idx` — `*` — index glob for `tstats`\n"
                "- `exec_health_sc4s_idx` — `*` — index glob for SC4S error event searches\n"
                "- `exec_health_sigma` — `2` — stdevs below host mean → ALERT\n"
                "- `exec_health_silence_sec` — `3600` — seconds without data → DATA SILENT\n"
                "- `exec_health_latency_sec` — `300` — p95 index lag (seconds) before a host is DELAYED\n"
                "- `exec_health_heartbeat_sec` — `600` — seconds without `_internal` → missing heartbeat\n"
                "- `exec_health_drop_red_pct` — `50` — % below 7-day MA → RED\n"
                "- `exec_health_drop_yellow_pct` — `20` — % below 7-day MA → YELLOW\n"
                "- `exec_health_hec_baseline_eps` — `100` — rolling EPS before HEC silence is RED\n"
                "- `exec_health_hec_silence_min` — `5` — silent minutes to flag a HEC token\n"
                "- `exec_health_sc4s` — syslog / SC4S sourcetype filter\n"
                "- `exec_health_health_report` — splunkd health report (`health.log`, PeriodicHealthReporter)\n"
                "- `exec_health_hec_metrics` / `exec_health_hec_normalize` — per-token HEC metrics in `_introspection`\n"
                "- `exec_health_edge_mstats` — `index=_metrics`"
            ),
            "viz_alerts": md(
                "## Alerts\n"
                "Health alerts ship **disabled** (`enableSched = 0`) with **no email action**. "
                "AI calls do not use an alert or a webhook. SAVE and ASK call the provider directly with the `derekaiping` command.\n\n"
                "1. Confirm the searches return expected rows on your stack\n"
                "2. **Settings → Searches, reports, and alerts** (this app) → enable the health alerts you want\n"
                "3. Attach email or Slack **in Splunk Web** — do not put webhook URLs or passwords in this app\n\n"
                "Searches:\n"
                "- Ingestion below `predict()` 95% lower bound (hourly, last complete hour)\n"
                "- Host volume 2σ drop\n"
                "- HEC token silence\n"
                "- Host data silent with heartbeat\n"
                "- Data quality agent report (open findings + proposed fixes; enable email yourself — the agent never auto-fixes)"
            ),
            "viz_hec": md(
                "## HEC token names\n"
                "Optional lookup `lookups/hec_token_map.csv` columns: `token`, `token_name`, `owner`. "
                "Store only the identifier that already appears in `_internal` metrics — **never** the HEC token secret."
            ),
        },
        "layout": grid(
            [
                block("viz_header", 0, 0, 1200, 100),
                block("viz_dashboards", 0, 100, 600, 320),
                block("viz_heartbeat", 600, 100, 600, 320),
                block("viz_indexes", 0, 420, 600, 300),
                block("viz_macros", 600, 420, 600, 300),
                block("viz_alerts", 0, 720, 600, 320),
                block("viz_hec", 600, 720, 600, 320),
            ],
            include_time=False,
        ),
    }


# ---------------------------------------------------------------------------
# Saved searches (alerts) — rendered from the same search cores as the dashboards
# ---------------------------------------------------------------------------

SAVEDSEARCHES = ROOT / "default" / "savedsearches.conf"

SS_HEADER = """# GENERATED by tools/build_dashboards.py — edit the generator, not this file.
# Scheduled alerts are disabled on install so this app cannot email or page
# until an admin enables them and configures notification settings in Splunk Web.
# The "Exec Health Cache - ..." searches ship scheduled: they only refresh this
# app's KV Store caches so large estates load fast, and they never alert.
# Do not store SMTP passwords, API tokens, or Slack webhook URLs in this file.
"""

SS_INGESTION = (INGEST_PREDICT + r"""
| eval deviation_pct=if(prediction>0, round(((count-prediction)/prediction)*100, 1), 0)
| where isnotnull(lower) AND count < lower
""").strip()

SS_HOST_DROP = host_baseline_core() + r"""
| where baseline_state="ALERT"
| table _time, host, events, mean_vol, stdev_vol, lower_bound, z_score, baseline_state
"""

SS_HEC_SILENCE = hec_state_core() + r"""
| where hec_state="ALERT"
| table token, token_label, owner, baseline_eps, recent_events, silent_minutes
"""

SS_DATA_SILENT = (liveness_head("earliest=-24h latest=now") + r"""
| eval state=case(isnull(last_data) AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "HEARTBEAT ONLY", data_age_sec > `exec_health_silence_sec` AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "DATA SILENT", 1=1, "OK")
| where state="DATA SILENT" OR state="HEARTBEAT ONLY"
| eval last_data_received=strftime(last_data, "%Y-%m-%d %H:%M:%S"), last_internal_heartbeat=strftime(last_heartbeat, "%Y-%m-%d %H:%M:%S")
| table host, last_data_received, last_internal_heartbeat, data_age_sec, heartbeat_age_sec, state
""").strip()

# Shared alert settings. Per-entity alerts use digest_mode=0 because Splunk only
# applies alert.suppress.fields to per-result alerting.
SS_COMMON = [
    ("enableSched", "0"),
    ("realtime_schedule", "1"),
    ("schedule_window", "auto"),
    ("action.email", "0"),
    ("alert.expires", "24h"),
    ("alert.suppress", "1"),
    ("alert.track", "1"),
    # .conf names for the trigger condition; alert_type/alert_comparator/
    # alert_threshold are REST-only and Splunk logs them as invalid keys here.
    ("counttype", "number of events"),
    ("relation", "greater than"),
    ("quantity", "0"),
    ("request.ui_dispatch_view", "search"),
    ("display.general.type", "statistics"),
    ("display.page.search.tab", "statistics"),
]

SAVED_SEARCHES = [
    (
        "Exec Health - Ingestion below predicted lower bound",
        SS_INGESTION,
        "Fires when the last complete hour of indexed volume falls below the predict() 95% lower bound over the previous 7 days. Runs hourly (each run scores the hour that just closed), so weekend/after-hours seasonality is expected rather than flagged.",
        [
            ("cron_schedule", "7 * * * *"),
            ("dispatch.earliest_time", "-7d@h"),
            ("dispatch.latest_time", "@h"),
            ("alert.digest_mode", "1"),
            ("alert.severity", "4"),
            ("alert.suppress.period", "1h"),
        ],
    ),
    (
        "Exec Health - Host volume 2-sigma drop",
        SS_HOST_DROP,
        "Per-host volume in the latest complete 15-minute bucket vs that host's prior 24 hours (zero-filled, so a host that drops to 0 events is caught). Alerts when volume is more than exec_health_sigma standard deviations below the host mean.",
        [
            ("cron_schedule", "*/15 * * * *"),
            ("dispatch.earliest_time", "-25h@m"),
            ("dispatch.latest_time", "@m"),
            ("alert.digest_mode", "0"),
            ("alert.severity", "4"),
            ("alert.suppress.fields", "host"),
            ("alert.suppress.period", "1h"),
        ],
    ),
    (
        "Exec Health - HEC token silence",
        SS_HEC_SILENCE,
        "Flags HEC tokens whose previous hour averaged at least exec_health_hec_baseline_eps events/sec and that sent nothing in the last exec_health_hec_silence_min complete minutes.",
        [
            ("cron_schedule", "*/5 * * * *"),
            ("dispatch.earliest_time", "-2h@m"),
            ("dispatch.latest_time", "-1m@m"),
            ("alert.digest_mode", "0"),
            ("alert.severity", "5"),
            ("alert.suppress.fields", "token"),
            ("alert.suppress.period", "30m"),
        ],
    ),
    (
        "Exec Health - Host data silent with heartbeat",
        SS_DATA_SILENT,
        "Distinguishes a host that is still phoning home in _internal from a host that has stopped sending indexed data.",
        [
            ("cron_schedule", "*/15 * * * *"),
            ("dispatch.earliest_time", "-24h"),
            ("dispatch.latest_time", "now"),
            ("alert.digest_mode", "0"),
            ("alert.severity", "4"),
            ("alert.suppress.fields", "host"),
            ("alert.suppress.period", "1h"),
        ],
    ),
    (
        "Exec Health - Data quality agent report",
        Q_DQ_AGENT_FINDINGS + "\n| where status=\"open\"",
        "Agent cycle report: when Splunk Health tiles or learned ingestion bounds are not GREEN, investigates with tools, attaches a playbook hypothesis, and lists a proposed fix. Enable this search and add an email action in Splunk Web. The search never changes Splunk configuration.",
        [
            ("cron_schedule", "12 * * * *"),
            ("dispatch.earliest_time", "-24h"),
            ("dispatch.latest_time", "now"),
            ("alert.digest_mode", "1"),
            ("alert.severity", "4"),
            ("alert.suppress.period", "1h"),
        ],
    ),
]


# ---------------------------------------------------------------------------
# Best-practice alerts (Alerts page). Each one comes from a Splunk documentation
# page, named in "doc" and shown on the page. "threshold" says which values the
# page states and which are this app's own choice. They ship disabled
# (enableSched = 0, no email) like the Exec Health alerts above. Their names start
# "Exec Health Alert - ", not "Exec Health - ", so Self-heal never turns them on.
# ---------------------------------------------------------------------------

ALERT_PREFIX = "Exec Health Alert - "

DOC_PLATFORM = ("Splunk Enterprise Monitoring: Enable and configure platform alerts",
                "https://help.splunk.com/en/splunk-enterprise/administer/monitor/10.4/configure-the-monitoring-console/enable-and-configure-platform-alerts")
DOC_FORWARDERS = ("Splunk Enterprise Monitoring Console reference: Forwarders",
                  "https://help.splunk.com/en/splunk-enterprise/administer/monitor/10.4/monitoring-console-dashboard-reference/forwarders")
DOC_DATA_QUALITY = ("Splunk Enterprise Monitoring Console reference: Indexing: Inputs: Data Quality",
                    "https://help.splunk.com/en/splunk-enterprise/administer/monitor/10.4/monitoring-console-dashboard-reference/indexing-inputs-data-quality")
DOC_CLOUD_HEALTH = ("Splunk Cloud Platform Admin Manual: Use the Health dashboard",
                    "https://help.splunk.com/en/splunk-cloud-platform/administer/admin-manual/10.7/monitor-your-splunk-cloud-platform-deployment/use-the-health-dashboard")
DOC_HEALTH_REPORT = ("Splunk Cloud Platform Admin Manual: Monitor your deployment with the splunkd health report",
                     "https://help.splunk.com/en/splunk-cloud-platform/administer/admin-manual/10.7/monitor-your-splunk-cloud-platform-deployment/monitor-your-deployment-with-the-splunkd-health-report")
DOC_CUSTOM_INDEXES = ("Splunk Enterprise Managing Indexers: Create custom indexes",
                      "https://help.splunk.com/en/splunk-enterprise/administer/manage-indexers-and-indexer-clusters/10.4/manage-indexes/create-custom-indexes")
DOC_INDEXES_CONF = ("Splunk Enterprise Admin Manual: indexes.conf (lastChanceIndex)",
                    "https://help.splunk.com/en/splunk-enterprise/administer/admin-manual/10.0/configuration-file-reference/10.0.12-configuration-file-reference/indexes.conf")
DOC_CLOUD_INDEXES = ("Splunk Cloud Platform Admin Manual: Manage Splunk Cloud Platform indexes",
                     "https://help.splunk.com/en/splunk-cloud-platform/administer/admin-manual/10.7/manage-your-indexes-and-data-in-splunk-cloud-platform/manage-splunk-cloud-platform-indexes")
DOC_COMMUNITY_LASTCHANCE = ("Splunk Community: Lastchance index troubleshooting",
                            "https://community.splunk.com/t5/Getting-Data-In/Lastchance-index-troubleshooting/td-p/712364")

# A row per event source, newest first. Shared by the main and catch-all index alerts.
_INDEX_ROWS = r"""| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -count
| head 200
| table index, sourcetype, host, source, count, last_seen"""

ALERT_MAIN_INDEX = r"""| tstats count max(_time) as last_epoch where `exec_health_default_index` by index, sourcetype, host, source
| search NOT (`exec_health_main_expected`)
""" + _INDEX_ROWS

ALERT_CATCHALL_INDEX = r"""| tstats count max(_time) as last_epoch where `exec_health_catchall_index` by index, sourcetype, host, source
""" + _INDEX_ROWS

ALERT_MISSING_INDEX = r"""search index=_internal sourcetype=splunkd "unconfigured/disabled/deleted index"
| rex "index=(?<target_index>[^\s,]+)"
| rex "source=\"(?:source::)?(?<data_source>[^\"]*)\""
| rex "host=\"(?:host::)?(?<data_host>[^\"]*)\""
| rex "sourcetype=\"(?:sourcetype::)?(?<data_sourcetype>[^\"]*)\""
| stats count, max(_time) as last_epoch, values(host) as reported_by by target_index, data_sourcetype, data_host, data_source
| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -count
| head 200
| table target_index, data_sourcetype, data_host, data_source, count, last_seen, reported_by"""

ALERT_DATA_QUALITY = r"""search index=_internal sourcetype=splunkd (component=LineBreakingProcessor OR component=DateParserVerbose OR component=AggregatorMiningProcessor) (log_level=WARN OR log_level=ERROR)
| rex "data_source=\"(?<data_source>[^\"]*)\""
| rex "data_host=\"(?<data_host>[^\"]*)\""
| rex "data_sourcetype=\"(?<data_sourcetype>[^\"]*)\""
| rex "Context: source=(?<ctx_source>[^|]*)\|host=(?<ctx_host>[^|]*)\|(?<ctx_sourcetype>[^|]*)\|"
| eval data_source=coalesce(data_source, ctx_source, "unknown"), data_host=coalesce(data_host, ctx_host, "unknown"), data_sourcetype=coalesce(data_sourcetype, ctx_sourcetype, "unknown")
| eval issue=case(component="LineBreakingProcessor", "line breaking", component="DateParserVerbose", "timestamp extraction", component="AggregatorMiningProcessor", "line merging", 1=1, component)
| stats count, max(_time) as last_epoch, latest(_raw) as example by issue, data_sourcetype, data_source, data_host
| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S"), example=substr(example, 1, 300)
| sort 0 -count
| head 100
| table issue, data_sourcetype, data_source, data_host, count, last_seen, example"""

ALERT_QUEUES = r"""search index=_internal source=*metrics.log* group=queue
| where max_size_kb>0
| eval fill_pct=current_size_kb/max_size_kb*100
| stats avg(fill_pct) as avg_fill_pct, max(fill_pct) as max_fill_pct by host, name
| eval avg_fill_pct=round(avg_fill_pct, 1), max_fill_pct=round(max_fill_pct, 1)
| where avg_fill_pct>=90
| rename name as queue
| sort 0 -avg_fill_pct
| table host, queue, avg_fill_pct, max_fill_pct"""

ALERT_MEMORY = r"""search index=_introspection sourcetype=splunk_resource_usage component=Hostwide
| eval mem_used_pct='data.mem_used'/'data.mem'*100
| stats latest(mem_used_pct) as mem_used_pct, latest(data.mem_used) as mem_used_mb, latest(data.mem) as mem_mb, max(_time) as last_epoch by host
| eval mem_used_pct=round(mem_used_pct, 1), last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| where mem_used_pct>90
| sort 0 -mem_used_pct
| table host, mem_used_pct, mem_used_mb, mem_mb, last_seen"""

ALERT_DISK = r"""search index=_introspection sourcetype=splunk_disk_objects component=Partitions
| eval used_pct=('data.capacity'-'data.available')/'data.capacity'*100
| stats latest(used_pct) as used_pct, latest(data.capacity) as capacity_mb, latest(data.available) as available_mb by host, data.mount_point
| rename data.mount_point as mount_point
| eval used_pct=round(used_pct, 1)
| where used_pct>=80
| sort 0 -used_pct
| table host, mount_point, used_pct, available_mb, capacity_mb"""

ALERT_INDEXER_PROCESSOR = r"""| rest splunk_server=* /services/server/introspection/indexer
| eval status=lower(coalesce(status, "unknown"))
| where status!="normal"
| table splunk_server, status, reason"""

ALERT_SEARCH_PEER = r"""| rest splunk_server=local count=0 /services/search/distributed/peers
| where status!="Up"
| table title, peerName, status, version, server_roles"""

ALERT_FORWARDERS = r"""search index=_internal source=*metrics.log* group=tcpin_connections
| eval forwarder=coalesce(hostname, sourceHost, sourceIp)
| stats max(_time) as last_epoch, latest(fwdType) as fwd_type, latest(version) as version, latest(sourceIp) as source_ip by forwarder
| eval minutes_silent=round((now()-last_epoch)/60, 0), last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| where minutes_silent>15
| sort 0 -minutes_silent
| table forwarder, fwd_type, version, source_ip, last_seen, minutes_silent"""

ALERT_LICENSE_QUOTA = r"""search `exec_health_license_usage`
| stats sum(b) as bytes
| eval used_gb=round(bytes/1024/1024/1024, 2), quota_gb=`exec_health_license_quota_gb`
| where quota_gb>0
| eval used_pct=round(used_gb/quota_gb*100, 1)
| where used_pct>=90
| table used_gb, quota_gb, used_pct"""

ALERT_LICENSE_EXPIRY = r"""| rest splunk_server=local count=0 /services/licenser/licenses
| eval expires_in_days=round((expiration_time-now())/86400, 1), expires=strftime(expiration_time, "%Y-%m-%d")
| where status="EXPIRED" OR expires_in_days<=14
| sort 0 expires_in_days
| table label, type, status, expires, expires_in_days"""

ALERT_SKIPPED = r"""search index=_internal sourcetype=scheduler status=* status!=continued
| eval skipped=if(status="skipped", 1, 0)
| eventstats sum(skipped) as all_skipped, count as all_runs
| eval overall_skipped_pct=round(all_skipped/all_runs*100, 1)
| where overall_skipped_pct>25 AND skipped=1
| stats count as skips, max(overall_skipped_pct) as overall_skipped_pct by app, savedsearch_name, reason
| sort 0 -skips
| head 50
| table app, savedsearch_name, reason, skips, overall_skipped_pct"""

# id, title, area, scope, checks, threshold, docs, search, schedule, page window, severity
BEST_PRACTICE_ALERTS = [
    {
        "id": "main_index", "title": "Data landing in the default index (main)", "area": "Index hygiene",
        "scope": "Cloud and Enterprise",
        "checks": "Events written to main in the last hour, by index, sourcetype, host, and source. Splunk sends an input to main when it names no index, so this usually means an input, HEC token, or forwarder app is missing its index setting.",
        "threshold": "Splunk documents main as the default index for inputs that do not specify one, and says to set index in the input stanza. Firing on any event is this app's choice. Set exec_health_main_expected to the sourcetypes you do expect in main.",
        "docs": [DOC_CUSTOM_INDEXES],
        "search": ALERT_MAIN_INDEX, "cron": "17 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "3",
    },
    {
        "id": "catchall_index", "title": "Data in the last chance (catch-all) index", "area": "Index hygiene",
        "scope": "Cloud and Enterprise",
        "checks": "Events written to the catch-all index in the last hour. Splunk routes events whose index does not exist, or is computed at index time to a name that does not exist, to the lastChanceIndex when one is set.",
        "threshold": "Firing on any event is this app's choice. The index name is yours: set exec_health_catchall_index. Splunk Cloud names it lastchanceindex according to a Splunk Community answer; the Splunk Cloud index page does not name it, so check your Indexes page.",
        "docs": [DOC_INDEXES_CONF, DOC_CLOUD_INDEXES, DOC_COMMUNITY_LASTCHANCE],
        "search": ALERT_CATCHALL_INDEX, "cron": "19 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "missing_index", "title": "Events sent to an index that does not exist", "area": "Index hygiene",
        "scope": "Cloud and Enterprise",
        "checks": "splunkd.log warnings that an event arrived for an unconfigured, disabled, or deleted index. Without a last chance index those events are dropped.",
        "threshold": "Splunk documents that events sent to an index that does not exist are dropped, so create the index first. Matching the warning text unconfigured/disabled/deleted index is this app's choice; confirm the text on your version. Any event fires.",
        "docs": [DOC_CUSTOM_INDEXES, DOC_INDEXES_CONF],
        "search": ALERT_MISSING_INDEX, "cron": "21 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "data_quality", "title": "Event-processing issues (line breaking, timestamps, line merging)", "area": "Data onboarding",
        "scope": "Cloud and Enterprise",
        "checks": "WARN and ERROR lines in splunkd.log from the line breaker (LineBreakingProcessor), timestamp parser (DateParserVerbose), and line merger (AggregatorMiningProcessor), by sourcetype, source, and host.",
        "threshold": "The Monitoring Console Data Quality dashboard reads splunkd.log for line breaking, timestamp extraction, and line merging issues by sourcetype. It sets no threshold. The component names and firing on any event are this app's choice.",
        "docs": [DOC_DATA_QUALITY],
        "search": ALERT_DATA_QUALITY, "cron": "23 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "3",
    },
    {
        "id": "skipped_searches", "title": "Skipped search percentage above 25%", "area": "Search",
        "scope": "Cloud and Enterprise",
        "checks": "Share of scheduled search runs that were skipped in the last 24 hours. When it is above 25%, lists the skipped searches by app and skip reason.",
        "threshold": "25% is the Splunk Cloud Health dashboard threshold. The splunkd health report also measures skipped searches over the last 24 hours. Counting every scheduler status except continued as a run is this app's choice.",
        "docs": [DOC_CLOUD_HEALTH, DOC_HEALTH_REPORT],
        "search": ALERT_SKIPPED, "cron": "35 */3 * * *", "earliest": "-24h", "latest": "now",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "missing_forwarders", "title": "Missing forwarders", "area": "Forwarders",
        "scope": "Cloud and Enterprise",
        "checks": "Forwarders that connected to an indexer in the last 24 hours (metrics.log tcpin_connections) but not in the last 15 minutes.",
        "threshold": "The Monitoring Console counts a forwarder as active when it connected in the last 15 minutes, and its platform alert fires when one or more forwarders are missing. The 24-hour look-back that defines a known forwarder is this app's choice.",
        "docs": [DOC_PLATFORM, DOC_FORWARDERS],
        "search": ALERT_FORWARDERS, "cron": "*/15 * * * *", "earliest": "-24h", "latest": "now",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "saturated_queues", "title": "Saturated event-processing queues", "area": "Indexing",
        "scope": "Cloud and Enterprise",
        "checks": "Indexing queues (metrics.log group=queue) whose fill percentage, averaged over the last 15 minutes, is 90% or more.",
        "threshold": "90% averaged over 15 minutes is the Monitoring Console platform alert threshold.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_QUEUES, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "4",
    },
    {
        "id": "memory", "title": "Critical system physical memory usage", "area": "Resources",
        "scope": "Cloud and Enterprise (Cloud shows only the instances you can search)",
        "checks": "Instances whose latest host-wide memory use (_introspection Hostwide) is above 90%.",
        "threshold": "Above 90% is the Monitoring Console platform alert threshold. Splunk notes that Linux buffers and cache can trigger it. The 15-minute window is this app's choice.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_MEMORY, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "4",
    },
    {
        "id": "disk", "title": "Near critical disk usage", "area": "Resources",
        "scope": "Enterprise (on Cloud, Splunk manages indexer disks)",
        "checks": "Partitions that Splunk reads or writes (_introspection Partitions) with 80% or more of capacity used.",
        "threshold": "80% is the Monitoring Console platform alert threshold. The 1-hour window is this app's choice.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_DISK, "cron": "27 * * * *", "earliest": "-60m@m", "latest": "now",
        "page_earliest": "-60m", "severity": "4",
    },
    {
        "id": "indexer_processor", "title": "Abnormal state of indexer processor", "area": "Indexing",
        "scope": "Enterprise (Splunk Cloud may not allow REST calls to indexers)",
        "checks": "Indexers whose indexer introspection endpoint reports a state other than normal, such as throttled or stopped.",
        "threshold": "The Monitoring Console platform alert fires when one or more indexers report throttled or stopped. No number is involved.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_INDEXER_PROCESSOR, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "5",
    },
    {
        "id": "search_peer", "title": "Search peer not responding", "area": "Search",
        "scope": "Enterprise (Splunk Cloud manages search peers)",
        "checks": "Search peers this search head lists with a status other than Up.",
        "threshold": "The Monitoring Console platform alert fires when any search peer is unreachable. No number is involved.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_SEARCH_PEER, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "5",
    },
    {
        "id": "license_quota", "title": "Total license usage near daily quota", "area": "Licensing",
        "scope": "Enterprise (Splunk Cloud tracks usage against your entitlement)",
        "checks": "Today's license usage (license_usage.log type=Usage) against the daily quota you set in exec_health_license_quota_gb.",
        "threshold": "90% of the daily quota is the Monitoring Console platform alert threshold. The quota is yours to enter; with the default of 0 this alert never fires.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_LICENSE_QUOTA, "cron": "45 * * * *", "earliest": "@d", "latest": "now",
        "page_earliest": "@d", "severity": "4",
    },
    {
        "id": "license_expiry", "title": "Expired and soon to expire licenses", "area": "Licensing",
        "scope": "Enterprise, on the license manager (Splunk Cloud manages licenses)",
        "checks": "Licenses on this instance that have expired or expire within 14 days.",
        "threshold": "Two weeks is the Monitoring Console platform alert threshold.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_LICENSE_EXPIRY, "cron": "5 6 * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "3",
    },
]


def alert_name(alert: dict) -> str:
    return ALERT_PREFIX + alert["title"]


def _alert_description(alert: dict) -> str:
    sources = "; ".join(f"{title} <{url}>" for title, url in alert["docs"])
    return f"{alert['checks']} Threshold: {alert['threshold']} Source: {sources}"


def best_practice_saved_searches() -> list:
    out = []
    for alert in BEST_PRACTICE_ALERTS:
        out.append((
            alert_name(alert),
            alert["search"],
            _alert_description(alert),
            [
                ("cron_schedule", alert["cron"]),
                ("dispatch.earliest_time", alert["earliest"]),
                ("dispatch.latest_time", alert["latest"]),
                ("alert.digest_mode", "1"),
                ("alert.severity", alert["severity"]),
                ("alert.suppress.period", "1h"),
            ],
        ))
    return out


# Alerts page: enabled state from REST, last run from the scheduler log, and
# fired alerts from _audit, all for this app's best-practice alerts only.
Q_ALERTS_STATUS = r"""| rest splunk_server=local count=0 /servicesNS/-/splunk_exec_health/saved/searches
| search eai:acl.app="splunk_exec_health" title="Exec Health Alert - *"
| eval enabled=if(tostring(disabled)="0" AND tostring(is_scheduled)="1", "ENABLED", "DISABLED")
| table title, enabled, cron_schedule, next_scheduled_time
| append [ search index=_internal sourcetype=scheduler app=splunk_exec_health savedsearch_name="Exec Health Alert - *"
    | stats max(_time) as last_run_epoch, latest(status) as last_status, latest(result_count) as last_result_count by savedsearch_name
    | rename savedsearch_name as title ]
| append [ search index=_audit action=alert_fired ss_app=splunk_exec_health ss_name="Exec Health Alert - *"
    | stats max(_time) as last_fired_epoch, count as fired_7d by ss_name
    | rename ss_name as title ]
| stats first(enabled) as enabled, first(cron_schedule) as cron_schedule, first(next_scheduled_time) as next_scheduled_time, max(last_run_epoch) as last_run_epoch, first(last_status) as last_status, first(last_result_count) as last_result_count, max(last_fired_epoch) as last_fired_epoch, sum(fired_7d) as fired_7d by title
| where isnotnull(enabled)
| eval last_run=if(isnull(last_run_epoch), "never", strftime(last_run_epoch, "%Y-%m-%d %H:%M:%S")), last_fired=if(isnull(last_fired_epoch), "never", strftime(last_fired_epoch, "%Y-%m-%d %H:%M:%S")), fired_7d=coalesce(fired_7d, 0)
| table title, enabled, cron_schedule, next_scheduled_time, last_run, last_status, last_result_count, last_fired, fired_7d"""

# Click-only. The reply is text returned to the page; nothing is stored and
# nothing in Splunk is changed.
Q_ALERT_AI = ai_text_ask(r'''"Role: Splunk IQ alert assistant. A Splunk best-practice monitoring alert fired. Explain the most likely cause and suggest a fix that a Splunk admin applies by hand. Use only the facts. If a value is not in the facts, write not measured. Do not invent host names, indexes, or sourcetypes. When the alert is about data in the wrong index, such as main, a catch-all or last chance index such as lastchanceindex, or an index that does not exist, name each sourcetype and source and give the exact change: the index setting in the inputs.conf stanza on the forwarder, the default index of the HEC token, or a props.conf TRANSFORMS- class with a transforms.conf stanza that sets DEST_KEY = _MetaData:Index and FORMAT = the target index on the first heavy forwarder or indexer that parses the data. Say to create the target index first and to give the roles that search it access. On Splunk Cloud, say which changes are made in Splunk Web (Indexes page, HEC token settings) and which need a private app or the forwarder. For other alerts, give the Splunk setting or capacity change that addresses the cause. Nothing has been changed: do not claim that any change was made. Reply in under 450 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and use: Likely cause, Suggested fix, How to confirm, Confidence. Facts: "+facts+". Do not request secrets, passwords, or HEC token values."''')

ALERTS_JS = ROOT / "appserver" / "static" / "alerts_catalog.js"


def emit_alerts_js() -> None:
    """The Alerts page's list of alerts, with doc links, generated from BEST_PRACTICE_ALERTS."""
    rows = [{
        "id": a["id"], "query": "alert_" + a["id"], "name": alert_name(a), "title": a["title"],
        "area": a["area"], "scope": a["scope"], "checks": a["checks"], "threshold": a["threshold"],
        "docs": [{"title": t, "url": u} for t, u in a["docs"]], "schedule": a["cron"],
        "window": a["page_earliest"],
    } for a in BEST_PRACTICE_ALERTS]
    body = json.dumps(rows, indent=1, ensure_ascii=False)
    ALERTS_JS.write_text(
        "/* GENERATED by tools/build_dashboards.py from BEST_PRACTICE_ALERTS. Do not edit. */\n"
        "window.SplunkIQAlerts = " + body + ";\n", encoding="utf-8")
    print(f"wrote {ALERTS_JS.relative_to(ROOT)}")



def render_savedsearches() -> str:
    out = [SS_HEADER.rstrip("\n")]
    searches = ([(s, SS_COMMON) for s in SAVED_SEARCHES] + [(s, SS_COMMON) for s in best_practice_saved_searches()]
                + [(s, CACHE_COMMON) for s in CACHE_SAVED_SEARCHES])
    for (name, search, description, specific), common in searches:
        lines = [ln.rstrip() for ln in search.strip().splitlines() if ln.strip()]
        body = " \\\n".join(lines)
        out.append(f"\n[{name}]")
        out.append(f"search = {body}")
        out.append(f"description = {description}")
        merged = dict(common)
        merged.update(dict(specific))
        for key, value in sorted(merged.items()):
            out.append(f"{key} = {value}")
    return "\n".join(out) + "\n"



# Indexes named in lookups/feed_catalog.csv. An empty catalog searches a name that
# matches nothing, so these panels never fall through to every index.
def _catalog_indexes(state_clause: str) -> str:
    return (
        '[ | inputlookup feed_catalog where kind="index" AND (' + state_clause + ') '
        '| fields index '
        '| appendpipe [ | stats count | where count=0 | eval index="__no_feed_catalog__" ] '
        '| fields index | format ]'
    )


_FEED_STATES = 'expected_state="active" OR expected_state="catchall" OR expected_state="disabled_expected"'

Q_FEED_CATALOG = (
    "| tstats count max(_time) as last_epoch min(_time) as first_epoch where earliest=-30d@d latest=now "
    + _catalog_indexes(_FEED_STATES)
    + " by index sourcetype source\n"
    + r"""| lookup feed_catalog index OUTPUT expected_sourcetype expected_state min_silence_minutes notes
| where isnotnull(expected_state) AND expected_state!=""
| append [
    | inputlookup feed_catalog where kind="index"
    | where expected_state="active" OR expected_state="catchall" OR expected_state="disabled_expected"
    | eval is_stub=1
    | table index is_stub
]
| eventstats count as n by index
| where NOT (n>1 AND is_stub=1)
| eventstats max(last_epoch) as index_last by index
| lookup feed_catalog index OUTPUT expected_sourcetype expected_state min_silence_minutes notes
| eval thr=tonumber(min_silence_minutes)
| eval silent_min=if(isnotnull(last_epoch), round((now()-last_epoch)/60), null())
| eval index_silent_min=if(isnotnull(index_last), round((now()-index_last)/60), null())
| eval status=case(expected_state="catchall", "In the catch-all", isnull(last_epoch), "No events in 30 days", expected_state="disabled_expected", "Turned off on purpose", isnotnull(thr) AND index_silent_min>thr, "Gone quiet", isnotnull(thr) AND silent_min>thr, "Source gone quiet", expected_sourcetype!="" AND sourcetype!=expected_sourcetype, "Wrong sourcetype", isnotnull(first_epoch) AND first_epoch>relative_time(now(), "-7d"), "New this week", 1=1, "Healthy")
| eval last_event=strftime(last_epoch, "%F %T"), first_event=strftime(first_epoch, "%F %T")
| eval _color_rank=case(status="Gone quiet" OR status="No events in 30 days" OR status="Wrong sourcetype", 1, status="Source gone quiet" OR status="New this week" OR status="In the catch-all", 2, 1=1, 3)
| table index sourcetype source status last_event silent_min expected_sourcetype thr count first_event notes _color_rank
| sort _color_rank index -count
"""
)

Q_EMPTY_HOURS = (
    "| tstats count where earliest=-7d@h latest=@h "
    + _catalog_indexes('expected_state="active"')
    + " by _time index span=1h\n"
    + r"""| timechart span=1h sum(count) as count by index limit=0
| fillnull value=0
| untable _time index count
| stats count as hours, count(eval(count=0)) as empty_hours, max(eval(if(count=0, _time, null()))) as last_empty by index
| eval last_empty=if(isnotnull(last_empty), strftime(last_empty, "%F %T"), "")
| eval empty_pct=if(hours>0, round(100*empty_hours/hours, 1), 0)
| append [
    | inputlookup feed_catalog where kind="index" AND expected_state="active"
    | eval hours=round((relative_time(now(), "@h")-relative_time(now(), "-7d@h"))/3600, 0), empty_hours=hours, empty_pct=100, last_empty="", is_stub=1
    | table index hours empty_hours empty_pct last_empty is_stub
]
| eventstats count as n by index
| where NOT (n>1 AND is_stub=1)
| fields - n is_stub
| where index!="__no_feed_catalog__"
| eval _color_rank=if(empty_hours>0, 2, 3)
| sort 0 -empty_hours index
| table index hours empty_hours empty_pct last_empty _color_rank
"""
)

Q_QUARANTINE_DAILY = (
    "| tstats count where earliest=-7d@d latest=now "
    + _catalog_indexes('expected_state="catchall"')
    + " by _time sourcetype span=1d\n"
    + "| timechart span=1d sum(count) by sourcetype limit=15"
)

Q_QUARANTINE_ROWS = (
    "| tstats count max(_time) as last_epoch min(_time) as first_epoch where earliest=-7d@d latest=now "
    + _catalog_indexes('expected_state="catchall"')
    + " by index sourcetype source\n"
    + r"""| where index!="__no_feed_catalog__"
| eval last_event=strftime(last_epoch, "%F %T"), first_event=strftime(first_epoch, "%F %T")
| sort 0 index -count
| table index sourcetype source count first_event last_event
"""
)

Q_HEC_CONF_LOAD = r"""
search index=_internal sourcetype=splunkd component=HttpInputDataHandler "Failed to load HEC token configuration"
| timechart span=1d count by host limit=10
""".strip()

Q_PARSE_LINEBREAK = r"""
search index=_internal sourcetype=splunkd component=LineBreakingProcessor log_level=WARN
| rex field=_raw "data_source=\"(?<data_source>[^\"]*)\".*data_sourcetype=\"(?<data_sourcetype>[^\"]*)\""
| stats count by data_source data_sourcetype
| sort 0 -count
| eval _color_rank=1
| table data_source data_sourcetype count _color_rank
""".strip()

Q_PARSE_TIME = r"""
search index=_internal sourcetype=splunkd component=DateParserVerbose log_level=WARN
| rex field=_raw "Context:\s*(?<context>.{0,160})"
| stats count by context
| sort 0 -count
| head 50
| eval _color_rank=1
| table context count _color_rank
""".strip()


# Installed app names only. The Knowledge objects filter fills from this so
# you can tick apps before the heavier inventory searches finish.
Q_KO_APP_NAMES = r"""
| rest `exec_health_ko_rest` /services/apps/local
| rename title AS app_name
| eval label=coalesce(label, app_name)
| table app_name, label
| sort 0 app_name
""".strip()

# Asks the saved AI provider how to disable unused knowledge objects. The facts
# come from the page (counts plus sample unused names). The search never disables
# anything; it returns a suggestion and an estimated savings range.
Q_KO_CLEANUP = ai_text_ask(r'''"Role: Derek+ Knowledge Object cleaner. Recommend which unused knowledge objects to disable to improve search-head performance. Do not delete anything. Do not disable splunk_exec_health, search, launcher, Technology Add-ons, SA or DA add-ons, CIM, ES, ITSI, SOAR, UBA, ESCU, or other Required objects. A human must confirm every disable. Use only the inventory facts. If a number is not in the facts, write not measured. When the facts include measured search-head load, base every savings range on it: disabling an app cannot save more than that app's measured share, unused dashboards save almost nothing because nobody opens them, and most savings come from scheduled searches and accelerations that still run. Name the measured numbers in each savings reason. Reply in under 600 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and use: Priority actions, Leave alone. Then end with these lines and nothing after them, each on its own line, with fields separated by a semicolon. First exactly three savings lines, labeled as estimates not measurements: SAVE_CPU: low, medium, or high; rough percent range of search-head CPU such as 2-5%; confidence high, medium, or low; short reason. SAVE_SCHEDULED: low, medium, or high; rough percent range of scheduled-search load; confidence high, medium, or low; short reason. SAVE_MEMORY: low, medium, or high; rough percent range of search-head memory; confidence high, medium, or low; short reason. Then CONFIDENCE: high, medium, or low, then a short reason. Then SAVINGS: one sentence with the overall estimated range. Then one APP line for each app you recommend acting on, most important first, up to 15, using only app folder names from the facts: APP: app folder name; action (disable app, disable dashboards, disable macros, or review); short reason. Facts: "+facts+". Do not request secrets or HEC token values."''')

# Classify leftover unused app folders as KEEP (TA / premium / system) or REVIEW.
# The page already hid known prefixes; this pass catches odd folder names.
Q_KO_CLASSIFY = ai_text_ask(r'''"Role: Derek+ knowledge-object classifier. Decide which Splunk app folders must stay enabled for the platform, a Technology Add-on, a supporting add-on, or a premium product (ES, ITSI, SOAR, UBA, ESCU, CIM, DB Connect, Stream). KEEP those. REVIEW custom unused content. Reply with exactly two lines and nothing else. KEEP: comma-separated app folder names, or none. REVIEW: comma-separated app folder names, or none. Use only names from the facts. Facts: "+facts+". Do not request secrets."''')

# Measured search-head load by app over the last 7 days, used to ground the AI
# cleanup estimates and to rate their confidence. Platform instrumentation logs
# every search process every 10 seconds (component=PerProcess, with
# data.search_props app, type, provenance, role, sid), and the host every 10
# seconds (component=Hostwide: cpu_count, cpu_user_pct, cpu_system_pct, mem).
# pct_cpu is percent of one core, so one sample is pct_cpu/100*10 CPU-seconds.
# Only search heads count (role=head, and the Hostwide rows of those hosts).
# The ALL row holds the totals: capacity, busy percent, and coverage.
Q_KO_LOAD = r"""
search index=_introspection sourcetype=splunk_resource_usage ((component=PerProcess data.search_props.role=head data.search_props.sid=*) OR component=Hostwide)
| eval app=if(component="Hostwide", "ALL", coalesce('data.search_props.app', "unknown")), sid='data.search_props.sid'
| eval stype=lower(coalesce('data.search_props.type', "")), prov=lower(coalesce('data.search_props.provenance', ""))
| eval kind=case(component="Hostwide", "host", match(stype, "scheduled|summary"), "scheduled", match(stype, "acceleration"), "acceleration", match(prov, "^ui:"), "dashboard", 1=1, "adhoc")
| eval cpu_sec=if(kind!="host", tonumber('data.pct_cpu')/100*10, null()), mem_mb_sec=if(kind!="host", tonumber('data.mem_used')*10, null())
| eval busy=if(kind="host", tonumber('data.cpu_user_pct')+tonumber('data.cpu_system_pct'), null()), cores=if(kind="host", tonumber('data.cpu_count'), null()), host_mem=if(kind="host", tonumber('data.mem'), null())
| stats sum(cpu_sec) AS cpu_sec, sum(mem_mb_sec) AS mem_mb_sec, dc(sid) AS searches, sum(eval(if(kind="scheduled", cpu_sec, 0))) AS sched_cpu_sec, sum(eval(if(kind="acceleration", cpu_sec, 0))) AS accel_cpu_sec, sum(eval(if(kind="dashboard", cpu_sec, 0))) AS dash_cpu_sec, sum(eval(if(kind="adhoc", cpu_sec, 0))) AS adhoc_cpu_sec, avg(busy) AS busy, max(cores) AS cores, max(host_mem) AS host_mem, min(_time) AS t0, max(_time) AS t1 by host, app
| eventstats max(eval(if(app!="ALL", 1, 0))) AS is_head by host
| where is_head=1
| eval span_sec=if(app="ALL", t1-t0+10, null()), cap_cpu_sec=if(app="ALL", cores*span_sec, null()), used_cpu_sec=if(app="ALL", cores*span_sec*busy/100, null()), host_mem=if(app="ALL", host_mem, null())
| stats sum(cpu_sec) AS cpu_sec, sum(mem_mb_sec) AS mem_mb_sec, sum(searches) AS searches, sum(sched_cpu_sec) AS sched_cpu_sec, sum(accel_cpu_sec) AS accel_cpu_sec, sum(dash_cpu_sec) AS dash_cpu_sec, sum(adhoc_cpu_sec) AS adhoc_cpu_sec, sum(cap_cpu_sec) AS cap_cpu_sec, sum(used_cpu_sec) AS used_cpu_sec, sum(host_mem) AS host_mem, max(span_sec) AS span_sec, dc(host) AS hosts by app
| append [
    search index=_internal sourcetype=scheduler savedsearch_name=*
    | stats count(eval(status="success" OR status="completed")) AS sched_runs, count(eval(status="skipped")) AS skipped, sum(run_time) AS sched_run_sec, dc(savedsearch_name) AS sched_searches by app
    | appendpipe [ stats sum(sched_runs) AS sched_runs, sum(skipped) AS skipped, sum(sched_run_sec) AS sched_run_sec, sum(sched_searches) AS sched_searches | eval app="ALL" ]
]
| stats max(*) AS * by app
| eventstats max(eval(if(app="ALL", cap_cpu_sec, null()))) AS cap_all, max(eval(if(app="ALL", span_sec, null()))) AS span_all, max(eval(if(app="ALL", host_mem, null()))) AS mem_all, max(eval(if(app="ALL", sched_run_sec, null()))) AS sched_all, sum(eval(if(app!="ALL", cpu_sec, 0))) AS search_cpu_all
| fillnull value=0 cpu_sec mem_mb_sec searches sched_cpu_sec accel_cpu_sec dash_cpu_sec adhoc_cpu_sec sched_runs skipped sched_run_sec sched_searches
| eval cpu_sec=if(app="ALL", search_cpu_all, cpu_sec)
| eval cpu_pct=if(app="ALL", round(used_cpu_sec/cap_all*100, 2), round(cpu_sec/cap_all*100, 3))
| eval cpu_share=round(cpu_sec/search_cpu_all*100, 2)
| eval sched_cpu_pct=round(sched_cpu_sec/cap_all*100, 3), accel_cpu_pct=round(accel_cpu_sec/cap_all*100, 3), dash_cpu_pct=round(dash_cpu_sec/cap_all*100, 3), adhoc_cpu_pct=round(adhoc_cpu_sec/cap_all*100, 3)
| eval avg_mem_mb=round(mem_mb_sec/span_all, 1), mem_pct=round(mem_mb_sec/span_all/mem_all*100, 3)
| eval sched_share=round(sched_run_sec/sched_all*100, 2), sched_run_sec=round(sched_run_sec, 0), cpu_sec=round(cpu_sec, 0)
| eval coverage_days=round(span_all/86400, 1), hosts=if(app="ALL", hosts, null())
| eval _order=if(app="ALL", 0, 1)
| sort 0 _order -cpu_sec -sched_run_sec
| head 400
| table app, cpu_sec, cpu_pct, cpu_share, sched_cpu_pct, accel_cpu_pct, dash_cpu_pct, adhoc_cpu_pct, avg_mem_mb, mem_pct, searches, sched_runs, skipped, sched_run_sec, sched_searches, sched_share, hosts, coverage_days
""".strip()

# Usage inputs and status rules shared by the live knowledge-object searches and
# the cached variants that swap _KO_VIEW_HITS, _KO_APP_HITS, and _KO_SCHED for the cache.
KO_UI_PAGES = "search|reports|dashboards|alerts|home|job_manager|job_management|report|alert|search_job_inspector"
_KO_WEB = r"""search index=_internal (sourcetype=splunk_web_access OR sourcetype=splunkd_ui_access) method=GET status=200 earliest=-$tok_ko_window$"""
_KO_SCHED = r"""search index=_internal sourcetype=scheduler earliest=-$tok_ko_window$ savedsearch_name=*
    | stats max(_time) AS last_epoch by savedsearch_name
    | rename savedsearch_name AS ss"""
_KO_VIEW_HITS = _KO_WEB + r"""
    | rex field=uri_path "/app/(?<app_name>[^/]+)/(?<ko_name>[^/?]+)$"
    | where isnotnull(app_name) AND isnotnull(ko_name)
    | where NOT match(ko_name, "^(""" + KO_UI_PAGES + r""")$")
    | stats max(_time) AS last_epoch, count AS views, dc(user) AS users by app_name ko_name"""
_KO_APP_HITS = _KO_WEB + r"""
    | rex field=uri_path "/app/(?<app_name>[^/]+)/"
    | where isnotnull(app_name) AND app_name!="-" AND app_name!="launcher"
    | stats max(_time) AS last_epoch, count AS views, dc(user) AS users by app_name"""
KO_LAST_USED = r"""| eval src=mvjoin(src, "|")
| where match(src, "inv")
| eval last_used=if(isnotnull(last_epoch), strftime(last_epoch, "%Y-%m-%d %H:%M"), "never")"""
KO_RANK = r'| eval _color_rank=case(usage="Unused", 1, usage="Disabled", 2, 1=1, 3)'
KO_VIEW_STATUS = "\n".join((KO_LAST_USED, r"""| eval views=coalesce(views, 0), users=coalesce(users, 0), enabled=if(enabled=0, 0, 1)
| eval usage=case(enabled=0, "Disabled", isnull(last_epoch), "Unused", 1=1, "In use")""", KO_RANK))
KO_REF_STATUS = "\n".join((KO_LAST_USED, r"""| eval refs=coalesce(refs, 0), enabled=if(enabled=0, 0, 1)
| eval usage=case(enabled=0, "Disabled", refs=0, "Unused", 1=1, "In use")""", KO_RANK, r"""| sort 0 _color_rank app_name ko_name
| table app_name, ko_name, owner, sharing, last_used, refs, usage"""))

# Knowledge objects on this search head. Inventory is REST. Last used for
# dashboards and apps is UI access in _internal. Macros and lookup files are
# unused when no saved search in the look-back references them; last used is
# the latest scheduler run of a search that does.
Q_KO_DASHBOARDS = (r"""
| rest `exec_health_ko_rest` /servicesNS/-/-/data/ui/views
| rename title AS ko_name, "eai:acl.app" AS app_name, "eai:acl.owner" AS owner, "eai:acl.sharing" AS sharing
| eval label=coalesce(label, ko_name)
| eval enabled=if((disabled="1" OR disabled="true") OR (isVisible="0" OR isVisible="false"), 0, 1)
| eval src="inv"
| fields app_name ko_name label owner sharing enabled src
| append [
    """ + _KO_VIEW_HITS + r"""
    | eval src="use"
]
| stats latest(label) AS label, latest(owner) AS owner, latest(sharing) AS sharing, max(enabled) AS enabled, max(last_epoch) AS last_epoch, max(views) AS views, max(users) AS users, values(src) AS src by app_name ko_name
""" + KO_VIEW_STATUS + r"""
| sort 0 _color_rank app_name ko_name
| table app_name, label, ko_name, owner, sharing, last_used, views, users, usage
""").strip()

Q_KO_APPS = (r"""
| rest `exec_health_ko_rest` /services/apps/local
| rename title AS app_name
| eval label=coalesce(label, app_name)
| eval enabled=if(disabled="1" OR disabled="true", 0, 1)
| eval visible=if(visible="1" OR visible="true", 1, 0)
| eval src="inv"
| fields app_name label owner enabled visible src version
| append [
    """ + _KO_APP_HITS + r"""
    | eval src="use"
]
| stats latest(label) AS label, latest(owner) AS owner, max(enabled) AS enabled, max(visible) AS visible, latest(version) AS version, max(last_epoch) AS last_epoch, max(views) AS views, max(users) AS users, values(src) AS src by app_name
""" + KO_VIEW_STATUS + r"""
| sort 0 _color_rank app_name
| table app_name, label, version, owner, visible, last_used, views, users, usage
""").strip()

Q_KO_MACROS = (r"""
| rest `exec_health_ko_rest` /servicesNS/-/-/admin/macros
| rename title AS ko_name, "eai:acl.app" AS app_name, "eai:acl.owner" AS owner, "eai:acl.sharing" AS sharing
| eval enabled=if(disabled="1" OR disabled="true", 0, 1)
| eval simple=replace(ko_name, "\(.*", "")
| eval src="inv"
| fields app_name ko_name simple owner sharing enabled src
| append [
    | rest `exec_health_ko_rest` /servicesNS/-/-/saved/searches
    | fields title search
    | rex field=search max_match=0 "`(?<simple>[A-Za-z0-9_]+)"
    | mvexpand simple
    | eval ss=title, src="ref"
    | fields simple ss src
]
| append [
    """ + _KO_SCHED + r"""
    | eval src="run"
    | fields ss last_epoch src
]
| eventstats max(last_epoch) AS ss_last by ss
| stats latest(app_name) AS app_name, latest(ko_name) AS ko_name, latest(owner) AS owner, latest(sharing) AS sharing, max(enabled) AS enabled, dc(eval(if(src="ref", ss, null()))) AS refs, max(ss_last) AS last_epoch, values(src) AS src by simple
""" + KO_REF_STATUS + r"""
""").strip()

Q_KO_LOOKUPS = (r"""
| rest `exec_health_ko_rest` /servicesNS/-/-/data/lookup-table-files
| rename title AS ko_name, "eai:acl.app" AS app_name, "eai:acl.owner" AS owner, "eai:acl.sharing" AS sharing
| eval enabled=1, src="inv"
| fields app_name ko_name owner sharing enabled src
| append [
    | rest `exec_health_ko_rest` /servicesNS/-/-/saved/searches
    | fields title search
    | rex field=search max_match=0 "(?i)(?:inputlookup|outputlookup|lookup)\s+(?:(?:local|append|update|override|dedup|maxmatches|minmatches)=\S+\s+)*(?<file>[A-Za-z0-9_.-]+)"
    | mvexpand file
    | eval ss=title, ko_name=if(match(file, "\.(csv|kmz)$"), file, file.".csv"), src="ref"
    | fields ko_name ss src
]
| append [
    """ + _KO_SCHED + r"""
    | eval src="run"
    | fields ss last_epoch src
]
| eventstats max(last_epoch) AS ss_last by ss
| stats latest(app_name) AS app_name, latest(owner) AS owner, latest(sharing) AS sharing, max(enabled) AS enabled, dc(eval(if(src="ref", ss, null()))) AS refs, max(ss_last) AS last_epoch, values(src) AS src by ko_name
""" + KO_REF_STATUS + r"""
""").strip()


# Scheduler log rows for the app's own Exec Health searches. The heal panel uses
# these to find scheduled slots that never ran. One row per run, not a list(),
# because list() is capped at 100 values and a */5 search has 288 runs a day.
Q_HEAL_RUNS = r"""
search index=_internal sourcetype=scheduler savedsearch_name="Exec Health - *" earliest=-$tok_heal_window$
| eval run_epoch=_time
| fields savedsearch_name run_epoch
| sort 0 savedsearch_name run_epoch
""".strip()


# ---------------------------------------------------------------------------
# Result caches
# ---------------------------------------------------------------------------
# A scheduled "Exec Health Cache - ..." search runs the same SPL as the live
# panel and writes its rows to a KV Store collection, then records when it ran
# in exec_health_cache_meta. The REST handler reads that record and, when the
# cache is fresh, runs the cheap inputlookup reader instead of the live search.
# A missing, stale, or failed cache always falls back to the live search. So does
# a cache written by a different app version, so an upgrade never shows rows built
# with the old logic.
# KV Store field names cannot start with "_", so _x is stored as u_x.

CACHE_SS_PREFIX = "Exec Health Cache - "
CACHE_META = "exec_health_cache_meta"
CACHE_META_FIELDS = ["_key", "dataset", "cached_at", "rows", "covered_from", "app_version"]


def cache_collection(dataset: str) -> str:
    return f"exec_health_cache_{dataset}"


def _table_fields(spl: str) -> list:
    tables = [ln for ln in spl.strip().splitlines() if ln.startswith("| table ")]
    if not tables:
        raise SystemExit("cache producer needs a final | table")
    return [f for f in re.split(r"[,\s]+", tables[-1][len("| table "):].strip()) if f]


def _stored(field: str) -> str:
    return "u" + field if field.startswith("_") else field


def _meta_write(dataset: str, stats: str = "stats count AS rows") -> str:
    return (
        f"\n| {stats}"
        f'\n| eval _key="{dataset}", dataset="{dataset}", cached_at=now(), app_version="{APP_VERSION}"'
        f"\n| outputlookup append=true key_field=_key {CACHE_META}"
    )


def cache_producer(dataset: str, spl: str, fields: list | None = None) -> str:
    """Live SPL plus the write to the cache collection and the meta record."""
    fields = fields or _table_fields(spl)
    body = spl.strip()
    renames = [f"{f} AS {_stored(f)}" for f in fields if f.startswith("_")]
    if renames:
        body += "\n| rename " + ", ".join(renames)
    return (
        body
        + "\n| table " + ", ".join(_stored(f) for f in fields)
        + "\n| streamstats count AS cache_order"
        + f"\n| outputlookup {cache_collection(dataset)}"
        + _meta_write(dataset)
    )


def cache_reader(dataset: str, fields: list, where: str = "") -> str:
    """Cached rows in the order the producer wrote them, with the live field names."""
    renames = [f"{_stored(f)} AS {f}" for f in fields if f.startswith("_")]
    return (
        f"| inputlookup {cache_collection(dataset)}"
        + (f"\n| search {where}" if where else "")
        + "\n| sort 0 num(cache_order)"
        + ("\n| rename " + ", ".join(renames) if renames else "")
        + "\n| table " + ", ".join(fields)
    )


DQ_CORE_FIELDS = [
    "issue", "severity", "entity", "evidence", "suggested_fix", "fix_type", "proposed_config",
    "action", "tool_fwdType", "tool_conn", "tool_err_component", "tool_err_count",
]
HEARTBEAT_STATS_FIELDS = ["host", "first_bucket", "last_bucket", "typical_gap", "p95_gap", "samples"]

_DQ_CORE = dq_agent_findings_core()
assert Q_DQ_AGENT_FINDINGS.startswith(_DQ_CORE)
DQ_FINDINGS_TAIL = Q_DQ_AGENT_FINDINGS[len(_DQ_CORE):]
Q_DQ_AGENT_FINDINGS_CACHED = cache_reader("dq_findings", DQ_CORE_FIELDS) + DQ_FINDINGS_TAIL

# The cache holds the 7-day gap statistics. The newest heartbeat comes from a
# 2-hour tstats on every read, so a host that went quiet after the cache ran
# is still caught.
Q_HEARTBEAT_LEARNED_CACHED = (
    cache_reader("heartbeat", HEARTBEAT_STATS_FIELDS, "host=$host_filter$")
    + r"""
| append [
    | tstats max(_time) AS recent_beat where index=_internal host=$host_filter$ earliest=-2h latest=now by host
]
| stats max(first_bucket) AS first_bucket, max(last_bucket) AS last_bucket, max(typical_gap) AS typical_gap, max(p95_gap) AS p95_gap, max(samples) AS samples, max(recent_beat) AS recent_beat by host
| eval last_bucket=if(isnotnull(recent_beat) AND recent_beat>coalesce(last_bucket, 0), recent_beat, last_bucket)
| fillnull value=0 samples
| fields - recent_beat
"""
    + HEARTBEAT_BANDS
    + HEARTBEAT_VIEW
)

# Knowledge-object usage, one row per object per day: kind (view, app, or ss for
# a scheduled saved search), app_name, ko_name, day (local midnight epoch),
# last_epoch, views, users. Each run rescans only its own window (from
# dispatch.earliest_time), replaces those days, and keeps older days up to 92.
# A "coverage" row records the first day each run scanned, so the handler knows
# how many days of history the cache holds.
KO_USAGE_FIELDS = ["kind", "app_name", "ko_name", "day", "last_epoch", "views", "users"]
Q_KO_USAGE_BUILD = (
    r"""search index=_internal (((sourcetype=splunk_web_access OR sourcetype=splunkd_ui_access) method=GET status=200) OR (sourcetype=scheduler savedsearch_name=*))
| rex field=uri_path "/app/(?<web_app>[^/]+)/"
| rex field=uri_path "/app/(?<view_app>[^/]+)/(?<web_view>[^/?]+)$"
| eval web_view=if(match(web_view, "^("""
    + KO_UI_PAGES
    + r""")$"), null(), web_view)
| eval key=if(sourcetype="scheduler", "ss|".coalesce(app, "-")."|".savedsearch_name, mvappend(if(isnotnull(web_app) AND web_app!="-" AND web_app!="launcher", "app|".web_app."|".web_app, null()), if(isnotnull(web_view), "view|".view_app."|".web_view, null())))
| where isnotnull(key)
| eval day=relative_time(_time, "@d")
| stats max(_time) AS last_epoch, count AS views, values(user) AS users by key day
| rex field=key "^(?<kind>[^|]+)\|(?<app_name>[^|]*)\|(?<ko_name>.*)$"
| append [
    | makeresults
    | addinfo
    | eval kind="coverage", app_name="-", ko_name="-", day=relative_time(info_min_time, "@d"), views=0
]
| eval fresh=1
| inputlookup append=true """
    + cache_collection("ko_usage")
    + r"""
| eventstats max(eval(if(fresh=1 AND kind="coverage", day, null()))) AS scan_day
| where fresh=1 OR (day<scan_day AND day>=relative_time(now(), "-92d@d"))
| table """
    + ", ".join(KO_USAGE_FIELDS)
    + "\n| outputlookup "
    + cache_collection("ko_usage")
    + _meta_write("ko_usage", 'stats count AS rows, min(eval(if(kind="coverage", day, null()))) AS covered_from')
)

_KO_SINCE = r'| where day>=relative_time(now(), "-$tok_ko_window$@d")'
_KO_USAGE = "| inputlookup " + cache_collection("ko_usage")


def _ko_cached(live: str, swaps: list) -> str:
    out = live
    for old, new in swaps:
        if out.count(old) != 1:
            raise SystemExit(f"knowledge-object cache swap not found once: {old[:60]}")
        out = out.replace(old, new)
    return out


_KO_SCHED_CACHED = (
    _KO_USAGE + ' where kind="ss"\n    ' + _KO_SINCE
    + "\n    | stats max(last_epoch) AS last_epoch by ko_name\n    | rename ko_name AS ss"
)
Q_KO_DASHBOARDS_CACHED = _ko_cached(Q_KO_DASHBOARDS, [(
    _KO_VIEW_HITS,
    _KO_USAGE + ' where kind="view"\n    ' + _KO_SINCE
    + "\n    | stats max(last_epoch) AS last_epoch, sum(views) AS views, dc(users) AS users by app_name ko_name",
)])
Q_KO_APPS_CACHED = _ko_cached(Q_KO_APPS, [(
    _KO_APP_HITS,
    _KO_USAGE + ' where kind="app"\n    ' + _KO_SINCE
    + "\n    | stats max(last_epoch) AS last_epoch, sum(views) AS views, dc(users) AS users by app_name",
)])
Q_KO_MACROS_CACHED = _ko_cached(Q_KO_MACROS, [(_KO_SCHED, _KO_SCHED_CACHED)])
Q_KO_LOOKUPS_CACHED = _ko_cached(Q_KO_LOOKUPS, [(_KO_SCHED, _KO_SCHED_CACHED)])

# dataset -> (label, producer SPL, reader fields or None, cron, earliest, latest)
CACHES = {
    "areas": ("Executive status by area", cache_producer("areas", exec_area_rollup()),
              "1-59/5 * * * *", "-15m", "now"),
    "dq_findings": ("Data quality agent findings",
                    cache_producer("dq_findings", _DQ_CORE + "\n| table " + ", ".join(DQ_CORE_FIELDS)),
                    "3-59/15 * * * *", "-24h", "now"),
    "baseline": ("Host 24-hour volume baseline",
                 cache_producer("baseline", host_baseline_core() + BASELINE_VIEW),
                 "6-59/15 * * * *", "-25h@m", "@m"),
    "heartbeat": ("Host heartbeat pattern",
                  cache_producer("heartbeat", heartbeat_learned_stats() + "\n| table " + ", ".join(HEARTBEAT_STATS_FIELDS)),
                  "2 * * * *", "-7d@h", "now"),
    "host_season": ("Host same-hour volume",
                    cache_producer("host_season", season_core("host") + HOST_SEASON_VIEW),
                    "4 * * * *", "-8d@h", "@h"),
    "index_season": ("Index same-hour volume", cache_producer("index_season", Q_INDEX_SEASON),
                     "5 * * * *", "-8d@h", "@h"),
    "empty_hours": ("Feed catalog empty hours", cache_producer("empty_hours", Q_EMPTY_HOURS),
                    "7 * * * *", "-7d@h", "@h"),
    "topo_full": ("Data topology map", cache_producer("topo_full", Q_TOPO_FULL),
                  "9,39 * * * *", "-24h", "now"),
    "ko_usage": ("Knowledge object usage", Q_KO_USAGE_BUILD, "17 * * * *", "-1d@d", "now"),
    "ko_load": ("Knowledge object load", cache_producer("ko_load", Q_KO_LOAD), "21 */4 * * *", "-7d@h", "now"),
}

CACHE_SAVED_SEARCHES = [
    (
        CACHE_SS_PREFIX + label,
        spl,
        f"Refreshes the {cache_collection(dataset)} KV Store cache so the {label.lower()} panel loads without rerunning its search. "
        "Writes only this app's own collections and never alerts. If it is disabled or late, the panel runs the live search instead.",
        [
            ("enableSched", "1"),
            ("cron_schedule", cron),
            ("dispatch.earliest_time", earliest),
            ("dispatch.latest_time", latest),
        ],
    )
    for dataset, (label, spl, cron, earliest, latest) in CACHES.items()
] + [
    (
        CACHE_SS_PREFIX + "Knowledge object usage backfill (90 days)",
        Q_KO_USAGE_BUILD,
        "Run once by hand after install to load 90 days of knowledge-object usage into the cache, so the 30- and 90-day views read the cache right away. "
        "Without it, the cache builds up one day at a time and the page uses the live search until it covers the chosen window.",
        [
            ("enableSched", "0"),
            ("dispatch.earliest_time", "-90d@d"),
            ("dispatch.latest_time", "now"),
        ],
    ),
]

CACHE_COMMON = [
    ("schedule_window", "auto"),
    ("allow_skew", "2m"),
    ("action.email", "0"),
    ("alert.track", "0"),
    ("request.ui_dispatch_view", "search"),
    ("display.general.type", "statistics"),
    ("display.page.search.tab", "statistics"),
]

CACHE_COLLECTIONS = {CACHE_META: CACHE_META_FIELDS}
CACHE_COLLECTIONS.update({
    cache_collection(dataset): (
        KO_USAGE_FIELDS if dataset == "ko_usage"
        else [_stored(f) for f in _table_fields(spl.split("\n| streamstats count AS cache_order")[0])] + ["cache_order"]
    )
    for dataset, (label, spl, cron, earliest, latest) in CACHES.items()
})


def cache_spec(dataset: str, spl: str, max_age: int, cover_param: str = "") -> dict:
    spec = {"dataset": dataset, "spl": spl.strip(), "max_age": max_age, "earliest": "-24h", "latest": "now",
            "app_version": APP_VERSION}
    if cover_param:
        spec["cover_param"] = cover_param
    return spec


def render_cache_conf() -> tuple:
    """collections.conf and transforms.conf blocks for every cache collection."""
    coll, trans = [], []
    for name, fields in CACHE_COLLECTIONS.items():
        coll.append(f"\n[{name}]\nenforceTypes = false\nreplicate = false")
        trans.append(
            f"\n[{name}]\nexternal_type = kvstore\ncollection = {name}\nfields_list = {', '.join(fields)}"
            "\ncase_sensitive_match = false"
        )
    return "\n".join(coll) + "\n", "\n".join(trans) + "\n"


def emit_catalog() -> None:
    """Named searches the HTML pages may run. The REST handler only ever runs a
    name from this file, never SPL from the browser, and only the entries marked
    write=True can be triggered by a click."""

    def entry(spl: str, earliest: str = "-24h", latest: str = "now", params: list | None = None,
              count: int = 200, timeout: int = 90, write: bool = False, cache: dict | None = None) -> dict:
        out = {"spl": spl.strip(), "earliest": earliest, "latest": latest,
               "params": params or [], "count": count, "timeout": timeout, "write": write}
        if cache:
            out["cache"] = cache
        return out

    asked = Q_DQ_AGENT_FINDINGS + "\n" + Q_DQ_AGENT_ASK
    QUEUE_RENAME = "\n| rename _finding_id AS finding_ref, _ai_brief AS ai_brief_text"
    gate = ["tok_ask", "tok_cell", "tok_row_status", "tok_finding_id"]
    catalog = {
        "areas": entry(exec_area_rollup(), "-15m", "now", count=20,
                       cache=cache_spec("areas", cache_reader("areas", _table_fields(exec_area_rollup())), 900)),
        "license_daily": entry(Q_LICENSE_DAILY, "-15d@d", "@d", count=30),
        "live": entry(Q_LIVE, "-15m", "now", count=5),
        "live_by_index": entry(Q_LIVE_BY_INDEX, "-15m", "now", count=50, timeout=120),
        "indexed_by_index": entry(Q_INDEXED_BY_INDEX, "-4h", "now", count=50, timeout=120),
        "agent_counts": entry(Q_DQ_AGENT_FINDINGS + "\n" + EXEC_AGENT_COUNTS, "-24h", "now", count=5, timeout=120,
                              cache=cache_spec("dq_findings", Q_DQ_AGENT_FINDINGS_CACHED + "\n" + EXEC_AGENT_COUNTS, 1800)),
        "top_indexes": entry(Q_TOP_INDEXES, "-7d@d", "@d", count=12),
        "state_counts": entry(Q_STATE_COUNTS, "-24h", "now", ["host_filter"], count=10),
        "phone_home": entry(Q_PHONE_HOME, "-24h", "now", ["host_filter"], count=300),
        "heartbeat_learned": entry(Q_HEARTBEAT_LEARNED, "-7d@h", "now", ["host_filter"], count=300, timeout=120,
                                   cache=cache_spec("heartbeat", Q_HEARTBEAT_LEARNED_CACHED, 7800)),
        "host_season": entry(Q_HOST_SEASON, "-8d@h", "@h", ["host_filter"], count=300, timeout=120,
                             cache=cache_spec("host_season", cache_reader("host_season", _table_fields(HOST_SEASON_VIEW), "host=$host_filter$"), 3900)),
        "index_season": entry(Q_INDEX_SEASON, "-8d@h", "@h", count=100, timeout=120,
                              cache=cache_spec("index_season", cache_reader("index_season", _table_fields(Q_INDEX_SEASON)), 3900)),
        "latency": entry(Q_LATENCY, "-15m@m", "now", ["host_filter"], count=300),
        "baseline": entry(Q_BASELINE_ALL, "-25h@m", "@m", ["host_filter"], count=300, timeout=120,
                          cache=cache_spec("baseline", cache_reader("baseline", _table_fields(BASELINE_VIEW), "host=$host_filter$"), 1200)),
        "features": entry(Q_HEALTH_FEATURES, "-15m", "now", count=100),
        "introspection": entry(Q_INTROSPECTION, "-4h", "now", count=100),
        "ingest_actions": entry(Q_INGEST_ACTIONS, "-4h", "now", count=300),
        "hec_state": entry(Q_HEC_STATE, "-2h@m", "-1m@m", count=100, timeout=120),
        "hec_time": entry(Q_HEC_TIMECHART, "-4h", "now", count=400),
        "hec_totals": entry(Q_HEC_TOTALS, "-4h", "now", count=5),
        "hec_handler": entry(Q_HEC_HANDLER, "-4h", "now", count=50),
        "hec_errors": entry(Q_HEC_ERRORS, "-4h", "now", count=100),
        "hec_input_errors": entry(Q_HEC_INPUT_ERRORS, "-4h", "now", count=100),
        "hec_flow": entry(Q_HEC_FLOW, "-4h", "now", count=80),
        "hec_conf_load": entry(Q_HEC_CONF_LOAD, "-7d@d", "now", count=200),
        "parse_linebreak": entry(Q_PARSE_LINEBREAK, "-24h", "now", count=100),
        "parse_time": entry(Q_PARSE_TIME, "-24h", "now", count=50),
        "feed_catalog": entry(Q_FEED_CATALOG, "-30d@d", "now", count=500, timeout=120),
        "empty_hours": entry(Q_EMPTY_HOURS, "-7d@h", "@h", count=100, timeout=120,
                             cache=cache_spec("empty_hours", cache_reader("empty_hours", _table_fields(Q_EMPTY_HOURS)), 3900)),
        "quarantine_daily": entry(Q_QUARANTINE_DAILY, "-7d@d", "now", count=200, timeout=120),
        "quarantine_rows": entry(Q_QUARANTINE_ROWS, "-7d@d", "now", count=200, timeout=120),
        "sc4s_time": entry(Q_SC4S_TIME, "-4h", "now", count=400),
        "sc4s_hosts": entry(Q_SC4S_HOSTS, "-4h", "now", count=100),
        "sc4s_errors": entry(Q_SC4S_ERRORS, "-4h", "now", count=100),
        "sc4s_err_time": entry(Q_SC4S_ERR_TIME, "-4h", "now", count=300),
        "edge_summary": entry(Q_EDGE_SUMMARY, "-4h", "now", count=5),
        "edge_tp": entry(Q_EDGE_THROUGHPUT, "-4h", "now", count=100),
        "edge_queue": entry(Q_EDGE_QUEUE, "-4h", "now", count=100),
        "edge_logs": entry(Q_EDGE_LOGS, "-4h", "now", count=100),
        "indexed": entry(Q_INDEXED_COMPARE, "-4h", "now", count=300),
        "topo_paths": entry(Q_TOPO_PATHS, "-4h", "now", count=100, timeout=120),
        "topo_overview": entry(Q_TOPO_OVERVIEW, "-24h", "now", count=740, timeout=120),
        "topo_full": entry(Q_TOPO_FULL, "-24h", "now", count=20000, timeout=150,
                           cache=cache_spec("topo_full", cache_reader("topo_full", _table_fields(Q_TOPO_FULL)), 3600)),
        "topo_focus_trend": entry(Q_TOPO_FOCUS_TREND, "-25h@m", "@m", ["tok_topo_environment", "tok_topo_ingest", "tok_topo_family", "tok_topo_endpoint", "tok_topo_index"], count=200, timeout=120),
        "heal_runs": entry(Q_HEAL_RUNS, "-24h", "now", ["tok_heal_window"], count=5000, timeout=120),
        "ko_app_names": entry(Q_KO_APP_NAMES, "-1m", "now", count=500, timeout=60),
        "ko_required": entry("| inputlookup exec_health_ko_required | table match, pattern, reason", "0", "now", count=500, timeout=30),
        "ko_dashboards": entry(Q_KO_DASHBOARDS, "-30d", "now", ["tok_ko_window"], count=4000, timeout=150,
                               cache=cache_spec("ko_usage", Q_KO_DASHBOARDS_CACHED, 7800, "tok_ko_window")),
        "ko_apps": entry(Q_KO_APPS, "-30d", "now", ["tok_ko_window"], count=500, timeout=120,
                         cache=cache_spec("ko_usage", Q_KO_APPS_CACHED, 7800, "tok_ko_window")),
        "ko_macros": entry(Q_KO_MACROS, "-30d", "now", ["tok_ko_window"], count=4000, timeout=150,
                           cache=cache_spec("ko_usage", Q_KO_MACROS_CACHED, 7800, "tok_ko_window")),
        "ko_lookups": entry(Q_KO_LOOKUPS, "-30d", "now", ["tok_ko_window"], count=4000, timeout=150,
                            cache=cache_spec("ko_usage", Q_KO_LOOKUPS_CACHED, 7800, "tok_ko_window")),
        "tcpin": entry(Q_TCPIN_PATHS, "-4h", "now", count=80),
        "topo_src_stats": entry(Q_TOPO_SRC_STATS, "-4h", "now", ["tok_data_source"], count=5),
        "topo_src_trend": entry(Q_TOPO_SRC_TREND, "-25h@m", "@m", ["tok_data_source"], count=120),
        "topo_src_outliers": entry(Q_TOPO_SRC_OUTLIERS, "-25h@m", "@m", ["tok_data_source"], count=50),
        "agent_queue": entry(asked + "\n" + Q_DQ_QUEUE_VIEW + QUEUE_RENAME, "-24h", "now", gate, count=100, timeout=120,
                             cache=cache_spec("dq_findings", Q_DQ_AGENT_FINDINGS_CACHED + "\n" + Q_DQ_AGENT_ASK + "\n" + Q_DQ_QUEUE_VIEW + QUEUE_RENAME, 1800)),
        "agent_sample": entry(Q_DQ_SAMPLE_LOOKUP, "0", "now", ["tok_fix_type", "tok_entity"], count=20, timeout=30),
        "agent_replies": entry(Q_DQ_AI_REPLIES, "0", "now", ["tok_finding_id", "tok_ai_ask"], count=5),
        "agent_list": entry(Q_DQ_AI_LIST, "0", "now", ["tok_ai_list"], count=100),
        "agent_recorded": entry(Q_DQ_RECORDED_READ, "0", "now", ["tok_finding_id", "tok_cell", "tok_row_status"], count=5),
        "decide": entry(Q_DQ_SAVE_DECISION, "0", "now", ["tok_finding_id", "tok_cell", "tok_row_status"], count=5, timeout=60, write=True),
        "ask": entry(Q_DQ_AI_ASK_WRITE, "0", "now", ["tok_ai_ask", "tok_cell", "tok_finding_id", "tok_entity", "tok_issue", "tok_ai_brief"], count=5, timeout=150, write=True),
        "ticket": entry(Q_DQ_AI_TICKET, "0", "now", ["tok_ai_ask", "tok_finding_id", "tok_entity", "tok_issue", "tok_ai_brief"], count=5, timeout=150, write=True),
        "ai_current": entry(Q_DQ_AI_CONN_TEST, "0", "now", count=5),
        "ai_providers": entry("| inputlookup dq_agent_ai_providers | table provider, provider_label, default_endpoint, notes", "0", "now", count=20),
        "ai_models": entry(Q_DQ_AI_MODELS, "0", "now", ["tok_cfg_provider"], count=50),
        # tok_cfg_key is read by bin/healthdash.py and stored in storage/passwords; it is
        # never a search parameter. tools/validate_keys.py fails if it comes back.
        "save_config": entry(Q_DQ_AI_SAVE_CONFIG, "0", "now", ["tok_cfg_save", "tok_cfg_provider", "tok_cfg_model"], count=5, timeout=60, write=True),
        "conn_test": entry(Q_DQ_AI_CONN_WRITE, "0", "now", ["tok_cfg_save", "tok_cfg_provider", "tok_cfg_model"], count=5, timeout=150, write=True),
        "ko_load": entry(Q_KO_LOAD, "-7d@h", "now", count=500, timeout=300,
                         cache=cache_spec("ko_load", cache_reader("ko_load", _table_fields(Q_KO_LOAD)), 16200)),
        "ko_cleanup": entry(Q_KO_CLEANUP, "0", "now", ["tok_ai_brief"], count=5, timeout=150, write=True),
        "ko_classify": entry(Q_KO_CLASSIFY, "0", "now", ["tok_ai_brief"], count=5, timeout=150, write=True),
        "alerts_status": entry(Q_ALERTS_STATUS, "-7d", "now", count=100, timeout=120),
        "alert_ai": entry(Q_ALERT_AI, "0", "now", ["tok_ai_brief"], count=5, timeout=150, write=True),
    }
    # One read-only search per best-practice alert: the same SPL the saved search runs.
    for alert in BEST_PRACTICE_ALERTS:
        catalog["alert_" + alert["id"]] = entry(alert["search"], alert["page_earliest"], "now", count=200, timeout=120)
    import re as _re
    for name, item in catalog.items():
        used = set(_re.findall(r"\$([a-z_]+)\$", item["spl"]))
        declared = set(item["params"])
        if used != declared:
            raise SystemExit(f"catalog {name}: tokens {sorted(used)} != params {sorted(declared)}")
        if "cache" in item:
            cached = set(_re.findall(r"\$([a-z_]+)\$", item["cache"]["spl"]))
            if not cached <= declared:
                raise SystemExit(f"catalog {name}: cache tokens {sorted(cached - declared)} not in params")
            if item["cache"].get("cover_param", "") not in declared | {""}:
                raise SystemExit(f"catalog {name}: cover_param is not a param")
    path = ROOT / "default" / "health_queries.json"
    path.write_text(json.dumps(catalog, indent=1), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


CACHE_BEGIN = "# BEGIN result caches (generated by tools/build_dashboards.py)"
CACHE_END = "# END result caches"


def emit_cache_conf() -> None:
    coll, trans = render_cache_conf()
    notes = {
        "collections.conf": "# Cached panel results written by the Exec Health Cache searches. Not replicated to\n"
                            "# indexers; only the search head reads them. Safe to empty: the next run refills them.\n",
        "transforms.conf": "",
    }
    for filename, block in (("collections.conf", coll), ("transforms.conf", trans)):
        path = ROOT / "default" / filename
        head, tail = path.read_text(encoding="utf-8"), ""
        if CACHE_BEGIN in head:
            if CACHE_END in head:
                tail = head[head.index(CACHE_END) + len(CACHE_END):].lstrip("\n")
            head = head[:head.index(CACHE_BEGIN)]
        path.write_text(
            head.rstrip("\n") + "\n\n" + CACHE_BEGIN + "\n" + notes[filename] + block.lstrip("\n")
            + CACHE_END + "\n" + tail,
            encoding="utf-8",
        )
        print(f"wrote {path.relative_to(ROOT)}")


def emit_searches() -> None:
    """Everything that carries SPL: savedsearches.conf, the cache conf blocks, and the
    page catalog. Use this instead of main() when the views do not change."""
    SAVEDSEARCHES.write_text(render_savedsearches(), encoding="utf-8")
    print(f"wrote {SAVEDSEARCHES.relative_to(ROOT)}")
    emit_cache_conf()
    emit_catalog()
    emit_alerts_js()


def main() -> None:
    VIEWS.mkdir(parents=True, exist_ok=True)
    SAVEDSEARCHES.write_text(render_savedsearches(), encoding="utf-8")
    print(f"wrote {SAVEDSEARCHES.relative_to(ROOT)}")
    pages = [
        ("executive_overview.xml", "Executive overview", "executive.html"),
        ("host_heartbeat.xml", "Host Heartbeat & Instance Health", "host.html"),
        ("hec_performance.xml", "HEC Token Performance", "hec.html"),
        ("sc4s_edge.xml", "SC4S Syslog & Edge/Ingest Processors", "sc4s.html"),
        ("data_topology.xml", "Data Topology", "topology.html"),
        ("knowledge_objects.xml", "Knowledge objects", "knowledge.html"),
        ("data_quality_agent.xml", "Derek+ Data Quality Agent", "agent.html"),
        ("health_reports.xml", "Reports", "reports.html"),
        ("health_alerts.xml", "Alerts", "alerts.html"),
        ("ai_provider_setup.xml", "AI provider setup", "setup.html"),
        ("readme.xml", "README", "readme.html"),
        ("about.xml", "About", "about.html"),
    ]
    for filename, label, template in pages:
        path = VIEWS / filename
        xml_text = (
            '<view template="splunk_exec_health:/static/' + template + '" type="html" '
            'isDashboard="true" isVisible="true">\n'
            '  <label>' + xml_escape(label) + '</label>\n'
            '</view>\n'
        )
        path.write_text(xml_text, encoding="utf-8")
        ET.fromstring(xml_text)
        print(f"wrote {path.relative_to(ROOT)}")
    emit_cache_conf()
    emit_catalog()
    emit_alerts_js()


if __name__ == "__main__":
    main()
