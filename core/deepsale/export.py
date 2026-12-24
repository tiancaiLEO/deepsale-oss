"""Safe local CSV and single-file HTML export.

Only current human-passed items are exported. Rejected, pending, unhandled and
needs-rejudge leads never enter either file. Every cell passes through
``_safe_cell`` before CSV serialization, and every HTML value is escaped. The
HTML is self-contained: inline CSS, no script, no CDN and no external resource.
An export records its own log row with ``execution_card_delta == 0``; generating
a report never increases the execution-card count.
"""

from __future__ import annotations

import csv
import html
import json
from datetime import datetime
from pathlib import Path

from .models import resolve_lead_links

REQUIRED_COLUMNS = (
    "lead_ref",
    "lead_code",
    "object_key",
    "batch_id",
    "object_type",
    "platform",
    "quote",
    "source_url",
    "parent_source_url",
    "comment_locator",
)
_DANGEROUS = ("=", "+", "-", "@", "\t", "\r", "\n")
# Zero-width and NUL characters are invisible to the reader but still precede a
# formula, so the escape decision looks past them as well as past whitespace.
_INVISIBLE = "\x00\u200b\u200c\u200d\u2060\ufeff"


def _safe_cell(value) -> str:
    """Escape CSV formula injection, including after leading whitespace.

    The prefix is stripped in a loop: a cell can mix whitespace and invisible
    characters before the formula (``"\\x00 =1+1"``, ``"\\u200b =1+1"``), and a
    single pass over one class would stop in front of the other and leave the
    formula in the leading position. The loop consumes both classes until the
    first visible character, and only then decides whether to quote.
    """
    text = "" if value is None else str(value)
    if not text:
        return ""
    if text[0] in _DANGEROUS:
        return "'" + text
    index = 0
    length = len(text)
    while index < length and (text[index].isspace() or text[index] in _INVISIBLE):
        index += 1
    if index < length and text[index] in _DANGEROUS:
        return "'" + text
    return text


def _safe_url(value) -> str:
    text = str(value or "").strip()
    folded = text.casefold()
    if folded.startswith("http://") or folded.startswith("https://"):
        return text
    return ""


def _items(store, *, task_id=None, object_keys=None) -> list[dict]:
    query = (
        "SELECT l.lead_id, l.code, l.task_id, l.first_batch_id, l.content_id, "
        "s.platform, s.object_type, s.stable_source_id, s.canonical_url, s.source_url, "
        "s.parent_stable_source_id, "
        "c.revision, c.content_hash, c.text, c.city, c.extended_json, "
        "d.decision, d.scope, d.actor, d.batch_id AS decision_batch, "
        "d.reason_code, d.reason_text "
        "FROM leads l JOIN decisions d ON d.lead_id = l.lead_id "
        "AND d.content_id = l.content_id "
        "JOIN sources s ON s.source_id = l.source_id "
        "JOIN contents c ON c.content_id = l.content_id "
        "WHERE d.decision = 'pass' AND d.actor = 'human' "
        "AND (? IS NULL OR l.task_id = ?) "
        "ORDER BY l.lead_id"
    )
    rows = store._connection.execute(query, (task_id, task_id)).fetchall()
    selected = set(object_keys) if object_keys is not None else None
    items = []
    for row in rows:
        object_key = "%s|%s|%s" % (
            row["platform"],
            row["object_type"],
            row["stable_source_id"],
        )
        if selected is not None and object_key not in selected:
            continue
        extended = json.loads(row["extended_json"])
        links = resolve_lead_links(
            object_type=row["object_type"],
            stable_source_id=row["stable_source_id"],
            parent_stable_source_id=row["parent_stable_source_id"],
            canonical_url=row["canonical_url"],
            source_url=row["source_url"],
        )
        batch_id = row["decision_batch"]
        if not batch_id or not store.batch_belongs_to_lead(
            batch_id, int(row["lead_id"]), int(row["content_id"])
        ):
            batch_id = store.matching_batch_for_lead(
                int(row["lead_id"]), int(row["content_id"])
            )
        items.append(
            {
                "lead_ref": row["code"],
                "lead_code": row["code"],
                "object_key": object_key,
                "batch_id": batch_id,
                "object_type": row["object_type"],
                "platform": row["platform"],
                "quote": row["text"],
                "source_url": links["source_url"],
                "parent_source_url": links["parent_source_url"],
                "comment_locator": links["comment_locator"],
                "city": row["city"],
                "extended": extended,
                "content_revision": "rev-%d" % int(row["revision"]),
                "content_hash": row["content_hash"],
            }
        )
    return items


def _headers(items: list[dict]) -> list[str]:
    headers = list(REQUIRED_COLUMNS)
    if "city" not in headers:
        headers.append("city")
    extra = sorted(
        {
            key
            for item in items
            for key in item["extended"]
            if key not in headers and key != "extended"
        }
    )
    for key in extra:
        headers.append(key)
    headers.append("extended")
    return headers


def _cell_value(item: dict, header: str):
    if header == "extended":
        return json.dumps(item["extended"], ensure_ascii=False, sort_keys=True)
    if header == "comment_locator":
        locator = item.get("comment_locator")
        return (
            json.dumps(locator, ensure_ascii=False, sort_keys=True)
            if locator
            else ""
        )
    if header in REQUIRED_COLUMNS or header == "city":
        # A canonical column is owned by the record itself; an extended field
        # with the same name may never overwrite it.
        return item.get(header)
    return item["extended"].get(header)


def _log(store, *, kind: str, path: Path, items: list[dict]) -> int:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with store._transaction() as connection:
        cursor = connection.execute(
            "INSERT INTO export_logs(workspace_id, client_id, kind, path, item_count, "
            "item_keys_json, execution_card_delta, exported_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (
                store.context.workspace,
                store.context.client,
                kind,
                str(path),
                len(items),
                json.dumps([item["object_key"] for item in items], ensure_ascii=False),
                stamp,
            ),
        )
        return int(cursor.lastrowid)


def export_csv(
    store,
    path,
    *,
    task_id: str | None = None,
    object_keys=None,
) -> dict:
    items = _items(store, task_id=task_id, object_keys=object_keys)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    headers = _headers(items)
    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        # A dynamic extended key reaches this point as a header cell too, so the
        # header row gets exactly the same formula-injection escaping as a value.
        writer.writerow([_safe_cell(header) for header in headers])
        for item in items:
            writer.writerow([_safe_cell(_cell_value(item, header)) for header in headers])
    log_id = _log(store, kind="csv", path=destination, items=items)
    return {
        "format": "csv",
        "path": str(destination),
        "rows": len(items),
        "item_keys": [item["object_key"] for item in items],
        "columns": headers,
        "export_id": log_id,
        "execution_card_delta": 0,
    }


def _html_document(items: list[dict]) -> str:
    articles = []
    for item in items:
        extended = item["extended"]
        rows = [
            ("Lead", item["lead_ref"]),
            ("Batch", item["batch_id"]),
            ("Revision", item["content_revision"]),
            ("Object type", item["object_type"]),
            ("Platform", item["platform"]),
        ]
        if item.get("city"):
            rows.append(("City", item["city"]))
        locator = item.get("comment_locator")
        if locator:
            rows.append(
                (
                    "Comment locator",
                    "parent %s / comment %s / stable %s"
                    % (
                        locator.get("parent_stable_source_id") or "",
                        locator.get("comment_id") or "",
                        locator.get("stable_source_id") or "",
                    ),
                )
            )
        for key in sorted(extended):
            rows.append((key, extended[key]))
        detail = "".join(
            "<dt>%s</dt><dd>%s</dd>" % (html.escape(str(key)), html.escape(str(value)))
            for key, value in rows
        )

        def source_paragraph(label: str, url: str, css_class: str = "source") -> str:
            if not url:
                return ""
            safe = _safe_url(url)
            value = (
                '<a href="%s" rel="noopener noreferrer">%s</a>'
                % (html.escape(safe, quote=True), html.escape(url))
                if safe
                else html.escape(url)
            )
            return '<p class="%s">%s: %s</p>' % (css_class, label, value)

        source_html = source_paragraph("Source", item.get("source_url") or "")
        parent_html = source_paragraph(
            "Parent post", item.get("parent_source_url") or "", "source parent"
        )
        extended_html = "".join(
            "<li><strong>%s</strong>: %s</li>"
            % (html.escape(str(key)), html.escape(str(value)))
            for key, value in sorted(extended.items())
        )
        articles.append(
            '<article class="lead" data-object-key="%s">'
            "<h2>%s</h2>"
            "<dl>%s</dl>"
            "<blockquote>%s</blockquote>"
            "%s%s%s"
            "</article>"
            % (
                html.escape(item["object_key"], quote=True),
                html.escape(item["lead_ref"]),
                detail,
                html.escape(item["quote"]),
                source_html,
                parent_html,
                ("<ul class=\"extended\">%s</ul>" % extended_html) if extended_html else "",
            )
        )
    return (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="deepsale-export" content="offline-sample">'
        "<title>DeepSale offline sample</title>"
        "<style>"
        "body{font-family:system-ui,sans-serif;margin:2rem;color:#1f2933;background:#fbfbf8}"
        "h1{font-size:1.4rem}"
        ".lead{border:1px solid #d8d8d0;border-radius:8px;padding:1rem 1.25rem;"
        "margin:1rem 0;background:#fff}"
        ".lead h2{font-size:1.05rem;margin:0 0 .5rem}"
        "dl{display:grid;grid-template-columns:max-content 1fr;gap:.25rem 1rem;margin:.5rem 0}"
        "dt{font-weight:600}dd{margin:0}"
        "blockquote{margin:.75rem 0;padding:.5rem .75rem;border-left:3px solid #8a9a5b;"
        "background:#f5f7ef;white-space:pre-wrap}"
        ".source{font-size:.9rem;word-break:break-all}"
        ".extended{margin:.5rem 0}"
        "</style></head><body>"
        "<h1>DeepSale offline sample</h1>"
        "<p>Offline sample: only current human-passed records are shown.</p>"
        "%s"
        "</body></html>" % "".join(articles)
    )


def export_html(
    store,
    path,
    *,
    task_id: str | None = None,
    object_keys=None,
) -> dict:
    items = _items(store, task_id=task_id, object_keys=object_keys)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(_html_document(items), encoding="utf-8")
    log_id = _log(store, kind="html", path=destination, items=items)
    return {
        "format": "html",
        "path": str(destination),
        "documents": len(items),
        "item_keys": [item["object_key"] for item in items],
        "export_id": log_id,
        "execution_card_delta": 0,
    }


def export_both(
    store,
    directory,
    *,
    task_id: str | None = None,
    object_keys=None,
    basename: str = "pipeline-export",
) -> dict:
    base = Path(directory)
    base.mkdir(parents=True, exist_ok=True)
    csv_result = export_csv(
        store,
        base / ("%s.csv" % basename),
        task_id=task_id,
        object_keys=object_keys,
    )
    html_result = export_html(
        store,
        base / ("%s.html" % basename),
        task_id=task_id,
        object_keys=object_keys,
    )
    return {
        "csv": csv_result,
        "html": html_result,
        "execution_card_delta": 0,
        "export_count_delta": 2,
    }


def export_count(store) -> int:
    return int(store._connection.execute("SELECT COUNT(*) FROM export_logs").fetchone()[0])
