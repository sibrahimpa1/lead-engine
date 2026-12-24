"""CSV that a spreadsheet can't execute. A lead can name their company =HYPERLINK(...); a cell that starts with a
formula character gets a leading apostrophe. Numbers stay numbers."""
import csv
import io


def cell(v):
    if isinstance(v, str) and v.lstrip(" ")[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return "'" + v
    return v


def write(rows):
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows({k: cell(v) for k, v in r.items()} for r in rows)
    return buf.getvalue().encode("utf-8", "replace").decode("utf-8")
