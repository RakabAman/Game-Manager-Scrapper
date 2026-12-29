"""Modern HTML export: one self-contained file.

The table is written here, so it can be read without JavaScript. The script
adds filtering, sorting and the Rows and Grid views from the same table rows.
"""
import base64
import html
import re
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PyQt5.QtGui import QImage, QPainter

from core import config
from core.cache_utils import _game_cache_dir_for_game, resolve_cover_art_cache_path
from core.import_export import (DEFAULT_HTML_COLUMNS, _get_link_options,
                                _savegame_locations, _web_url)

# Embedded covers are shrunk to fit this box (pixels)
EMBED_SIZE = (200, 280)
# IGDB serves this size itself (264x374), so linked covers are small too
IGDB_LINK_SIZE = "t_cover_big"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
NONE = '<span class="m">none</span>'


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _text(value) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value if v)
    return "" if value is None else str(value).strip()


def _split(value) -> List[str]:
    """A multi-value field as a list. 'Studio, Inc.' stays one name."""
    if isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value]
    else:
        parts = [p.strip() for p in re.split(r"[,;|\n]", str(value or ""))]
    out = []
    for p in filter(None, parts):
        if out and re.fullmatch(r"(?i)(inc|ltd|llc|co|corp|s\.a|gmbh)\.?", p):
            out[-1] += ", " + p
        elif p not in out:
            out.append(p)
    return out


def _parse_date(value: str):
    """(sortable YYYYMMDD, year) from IGDB or Steam date text, else ('', '')."""
    s = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%d %b, %Y", "%b %d, %Y", "%d %B, %Y", "%B %d, %Y",
                "%d %b %Y", "%b %Y", "%B %Y", "%Y"):
        try:
            d = datetime.strptime(s, fmt)
            return d.strftime("%Y%m%d"), str(d.year)
        except ValueError:
            pass
    m = re.search(r"\b(19|20)\d\d\b", s)
    return (m.group(0) + "0000", m.group(0)) if m else ("", "")


def _rating(game: Dict) -> str:
    try:
        return f"{float(game.get('user_rating')):.0f}"
    except (TypeError, ValueError):
        return ""


# ---------------------------------------------------------------- covers
def cover_urls(game: Dict):
    """(IGDB cover URL, other cover URL). Either may be empty."""
    own = _web_url(game.get("igdb_cover_art"))
    other = _web_url(game.get("cover_url"))
    if "images.igdb.com" in other:
        return own or other, ""
    return own, other


def _cached_cover(game: Dict, igdb: str, other: str) -> Optional[Path]:
    """Cached file for the IGDB cover if the game has one, else for Steam."""
    folder = _game_cache_dir_for_game(game)
    if igdb:
        for ext in IMAGE_EXTS:
            p = folder / f"igdb_coverart{ext}"
            if p.exists():
                return p
        for size in (None, "t_720p", IGDB_LINK_SIZE):
            url = re.sub(r"/t_\w+/", f"/{size}/", igdb) if size else igdb
            p = resolve_cover_art_cache_path(game, cover_url=url)
            if p:
                return Path(p)
        return None
    p = resolve_cover_art_cache_path(game, cover_url=other) if other else None
    p = p or resolve_cover_art_cache_path(game)
    return Path(p) if p else None


def _small_data_uri(path: Path) -> str:
    """The image as a small JPEG data URI, or '' if it cannot be read."""
    image = QImage(str(path))
    if image.isNull():
        return ""
    if image.width() > EMBED_SIZE[0] or image.height() > EMBED_SIZE[1]:
        image = image.scaled(*EMBED_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    flat = QImage(image.size(), QImage.Format_RGB32)
    flat.fill(Qt.white)  # JPEG has no transparency
    painter = QPainter(flat)
    painter.drawImage(0, 0, image)
    painter.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    if not flat.save(buf, "JPEG", 80):
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(bytes(data)).decode("ascii")


def cover_source(game: Dict, mode: str) -> str:
    igdb, other = cover_urls(game)
    if mode == "embed":
        try:
            path = _cached_cover(game, igdb, other)
            uri = _small_data_uri(path) if path else ""
            if uri:
                return uri
        except Exception:
            config.log_ignored()
    if igdb:
        return re.sub(r"/t_\w+/", f"/{IGDB_LINK_SIZE}/", igdb)
    return other


# ----------------------------------------------------------------- cells
def _link(url: str, label) -> str:
    url = _web_url(url)
    return (f'<a href="{_esc(url)}" target="_blank" rel="noopener">{_esc(label)}</a>'
            if url else "")


def _numbered(urls, limit=None) -> str:
    urls = [u for u in (_web_url(u) for u in urls) if u][:limit]
    return " ".join(_link(u, i) for i, u in enumerate(urls, 1)) or NONE


def _cell(key: str, game: Dict, opts: Dict) -> str:
    if key == "resources":
        trailers = game.get("trailers") or game.get("igdb_trailers") or []
        if isinstance(trailers, str):
            trailers = re.split(r"[,|;\n]+", trailers)
        return (f"<b>SS:</b> {_numbered(game.get('screenshots') or [], 5)}<br>"
                f"<b>TT:</b> {_numbered(trailers)}<br>"
                f"<b>MT:</b> {_numbered([game.get('trailer_webm')])}")
    if key == "links":
        app_id, igdb_id = _text(game.get("app_id")), _text(game.get("igdb_id"))
        found = [
            ("steam", "Steam", game.get("steam_link")
             or (f"https://store.steampowered.com/app/{app_id}" if app_id else "")),
            ("igdb", "IGDB", game.get("igdb_link")
             or (f"https://www.igdb.com/games/{igdb_id}" if igdb_id else "")),
            ("pcgw", "PCGW", game.get("pcgw_link")),
            ("steamdb", "SteamDB", game.get("steamdb_link")),
        ]
        links = [_link(url, name) for k, name, url in found if opts.get(k)]
        return " | ".join(filter(None, links)) or NONE
    if key in ("app_id", "igdb_id"):
        value = _text(game.get(key))
        if not value:
            return NONE
        if key == "app_id":
            url = game.get("steam_link") or (
                f"https://store.steampowered.com/app/{value}" if value.isdigit() else "")
        else:
            url = game.get("igdb_link") or f"https://www.igdb.com/games/{value}"
        return _link(url, value) or _esc(value)
    if key == "savegame_location":
        return "<br>".join(_esc(s) for s in _savegame_locations(game)) or NONE
    if key == "patch_version":
        value = _text(game.get("patch_version") or game.get("original_title_version"))
    elif key == "user_rating":
        value = _rating(game)
    else:
        value = _text(game.get(key))
    if not value:
        return NONE
    if key == "description":
        return f'<div class="d" tabindex="0">{_esc(value)}</div>'
    return _esc(value)


# ------------------------------------------------------------------ page
def _mix(color: str, base: str, amount: float) -> str:
    """Blend a configured colour into the theme background, to stay readable."""
    try:
        a = [int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return base
    b = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * amount + y * (1 - amount)):02x}" for x, y in zip(a, b))


def _tint_css() -> str:
    pct = config.HIGHLIGHT_DESATURATE_PERCENT
    colors = {k: config.desaturate_color(v, pct) for k, v in (
        ("fav", config.FAVORITE_COLOR), ("dup", config.DUPLICATE_COLOR),
        ("pl", config.PLAYED_COLOR), ("un", config.UNPLAYED_COLOR))}
    light = ";".join(f"--{k}:{_mix(v, '#ffffff', .3)}" for k, v in colors.items())
    dark = ";".join(f"--{k}:{_mix(v, '#1a2130', .25)}" for k, v in colors.items())
    edges = ";".join(f"--{k}-edge:{v if v.startswith('#') else '#' + v}" for k, v in colors.items())
    return (f":root{{{light};{edges}}}"
            f"@media (prefers-color-scheme:dark){{:root:not([data-theme=light]){{{dark}}}}}"
            f":root[data-theme=dark]{{{dark}}}"
            f"@media print{{:root:root:root{{{light}}}}}")


def export_games_to_html(path: str, games: List[Dict], title: Optional[str] = None,
                         open_after: bool = False, description_lines: int = 4,
                         columns: Optional[List[Dict]] = None) -> Optional[str]:
    try:
        columns = columns or DEFAULT_HTML_COLUMNS
        keys = [c["key"] for c in columns]
        opts = _get_link_options()
        mode = config.EXPORT_HTML_COVER_MODE
        thumbs = config.EXPORT_THUMBNAILS and "title" in keys
        lines = max(1, int(description_lines))

        counts = {}
        for g in games:
            t = _text(g.get("title")).lower()
            if t:
                counts[t] = counts.get(t, 0) + 1

        totals = {"All": len(games), "Played": 0, "Unplayed": 0, "Favorite": 0, "Duplicate": 0}
        rows = []
        for n, game in enumerate(games, 1):
            name = _text(game.get("title"))
            played, fav = bool(game.get("played")), bool(game.get("fav"))
            dup = counts.get(name.lower(), 0) > 1
            totals["Played" if played else "Unplayed"] += 1
            totals["Favorite"] += fav
            totals["Duplicate"] += dup
            kind = "fav" if fav else "dup" if dup else "pl" if played else "un"
            flags = " ".join(f for f, on in (("Played", played), ("Unplayed", not played),
                                             ("Favorite", fav), ("Duplicate", dup)) if on)
            date, year = _parse_date(game.get("release_date"))
            rating = _rating(game)
            cover = cover_source(game, mode)

            data = {"t": name, "s": flags, "r": rating, "date": date, "y": year}
            for attr, key in (("g", "genres"), ("mo", "game_modes"), ("th", "themes"),
                              ("pp", "player_perspective"), ("dev", "developer")):
                data[attr] = "|".join(_split(game.get(key)))
            data["dr"] = _text(game.get("game_drive"))
            data["sc"] = _text(game.get("scene_repack"))
            data["v"] = _text(game.get("patch_version") or game.get("original_title_version"))
            if "description" not in keys:  # the Rows view still shows it
                data["desc"] = _text(game.get("description"))
            if not thumbs:
                data["cover"] = cover

            cells = [f"<td>{n}</td>"]
            for key in keys:
                if key != "title":
                    css = {"description": "wrap", "savegame_location": "wrap"}.get(key)
                    cls = f' class="{css}"' if css else ""
                    cells.append(f"<td{cls}>{_cell(key, game, opts)}</td>")
                    continue
                version = data["v"]
                label = _esc(f"{name} ({version})" if version else name)
                marks = (" ✅" if played else "") + (" ♥" if fav else "") + (f" ★{rating}" if rating else "")
                img = ""
                if thumbs:
                    size = f'style="width:{config.EXPORT_THUMBNAIL_WIDTH}px;height:{config.EXPORT_THUMBNAIL_HEIGHT}px"'
                    img = (f'<img class="th" src="{_esc(cover)}" alt="" loading="lazy" {size}>'
                           if cover else f'<span class="th" {size}></span>')
                badges = "".join(f"<i>{f}</i>" for f in flags.split())
                cells.append(f'<td class="tt">{img}{label}{marks}<span class="badges">{badges}</span></td>')

            attrs = "".join(f' data-{k}="{_esc(v)}"' for k, v in data.items() if v != "")
            rows.append(f'<tr class="{kind}"{attrs}>{"".join(cells)}</tr>')

        # Settings widths are relative shares of the table
        widths = [max(c.get("width", 5), 1) for c in columns]
        total_width = sum(widths) or 1
        min_width = 48 + total_width * 14  # narrower screens scroll sideways
        # Phones: scale the whole table so the fixed Title column stays readable
        title_width = widths[keys.index("title")] if "title" in keys else total_width
        phone_width = max(min_width, min(2600, 48 + round(130 * total_width / title_width)))
        head = ['<th data-k="sn" tabindex="0">SN</th>']
        col_tags = ['<col style="width:48px">']
        for c, width in zip(columns, widths):
            col_tags.append(f'<col style="width:{width * 100 / total_width:.2f}%">')
            cls = ' class="tt"' if c["key"] == "title" else ""
            head.append(f'<th{cls} data-k="{_esc(c["key"])}" tabindex="0" '
                        f'title="{_esc(c["header"])}">{_esc(c["header"])}</th>')

        stats = "".join(f'<button type="button" data-status="{k}" aria-pressed="{str(k == "All").lower()}">'
                        f"<b>{v}</b>{k}</button>" for k, v in totals.items())
        selects = "".join(f'<select data-f="{k}" aria-label="{label}"><option value="">{label}: any</option></select>'
                          for k, label in (("g", "Genre"), ("mo", "Mode"), ("th", "Theme"),
                                           ("pp", "Perspective"), ("dr", "Drive"), ("dev", "Developer"),
                                           ("sc", "Scene/Repack")))
        heading = _esc(title or "Game Manager Export")
        page = _PAGE
        for token, value in (
                ("__TITLE__", heading),
                ("__DATE__", datetime.now().strftime("%Y-%m-%d %H:%M")),
                ("__TINTS__", _tint_css()), ("__LINES__", str(lines)),
                ("__SUMMARY__", ", ".join(f"{k.lower()} {v}" for k, v in totals.items())),
                ("__STATS__", stats), ("__SELECTS__", selects),
                ("__TOTAL__", str(len(games))), ("__HEAD__", "".join(head)),
                ("__SCRIPT__", _SCRIPT), ("__MINW__", str(min_width)), ("__PHONEW__", str(phone_width)),
                ("__COLS__", "".join(col_tags))):
            page = page.replace(token, value)
        # Rows go in last, so game text is never searched for placeholders
        before, after = page.split("__ROWS__")

        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(before + "\n".join(rows) + after, encoding="utf-8", errors="replace")
        if open_after:
            webbrowser.open(p.resolve().as_uri())
        return None
    except Exception as e:
        return f"Error exporting to HTML: {e}"


_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__TITLE__</title>
<script>document.addEventListener('error',function(e){var i=e.target;if(i.className!=='th')return;var s=document.createElement('span');s.className='th';s.style.cssText=i.style.cssText;i.replaceWith(s)},true)</script>
<style>
:root{--bg:#eef1f6;--card:#fff;--ink:#1b2330;--mute:#5d6778;--line:#d8dee8;--acc:#2f5d9e;--on:#fff;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#121722;--card:#1a2130;--ink:#e8ecf3;--mute:#9ea9bc;--line:#2d384c;--acc:#8ab4f8;--on:#121722;color-scheme:dark}}
:root[data-theme=dark]{--bg:#121722;--card:#1a2130;--ink:#e8ecf3;--mute:#9ea9bc;--line:#2d384c;--acc:#8ab4f8;--on:#121722;color-scheme:dark}
__TINTS__
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif;padding:env(safe-area-inset-top,0) 0 env(safe-area-inset-bottom,0)}
main{padding:8px 10px}
h1{font-size:17px;margin:0 4px 0 0}p{margin:0}a{color:var(--acc)}.m{color:var(--mute);font-size:13px}
.js-only{display:none!important}.js .js-only{display:flex!important}.js .static{display:none}.js .js-only[hidden]{display:none!important}
#bar,#panel{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:6px}
button,select,input{font:inherit;font-size:13px;color:inherit;background:var(--card);border:1px solid var(--line);border-radius:7px;padding:4px 9px;height:30px}
button,th{cursor:pointer}
button[aria-pressed=true],button[aria-expanded=true]{background:var(--acc);color:var(--on);border-color:var(--acc)}
.stats{gap:4px;max-width:100%;overflow-x:auto}.stats button{white-space:nowrap;padding:4px 8px}.stats b{margin-right:4px}
#q{flex:1 1 160px;min-width:0}
.seg button{border-radius:0;margin-left:-1px}.seg button:first-child{border-radius:7px 0 0 7px;margin:0}.seg button:last-child{border-radius:0 7px 7px 0}
#panel select{flex:1 1 140px;min-width:0;max-width:240px}#panel input{width:7.5em}
@media (min-width:700px) and (min-height:500px){.js #bar{position:sticky;top:0;z-index:5;background:var(--bg);padding:4px 0}}
.wrapbox{overflow:auto;max-height:80vh;border:1px solid var(--line);border-radius:8px;background:var(--card)}
table{border-collapse:separate;border-spacing:0;table-layout:fixed;width:100%;min-width:__MINW__px;font-size:13px;overflow-wrap:anywhere}
th,td{padding:7px 6px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line);border-right:1px solid var(--line);background:var(--card)}
th{position:sticky;top:0;z-index:2;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
th[aria-sort=ascending]::after{content:" \\2191"}th[aria-sort=descending]::after{content:" \\2193"}
.tt{position:sticky;left:0;z-index:1;font-weight:600}
th.tt{z-index:3}
.d{display:-webkit-box;-webkit-line-clamp:__LINES__;-webkit-box-orient:vertical;overflow:hidden;white-space:pre-line;overflow-wrap:anywhere;cursor:pointer}
.d.open{display:block}
img.th,span.th{display:inline-block;vertical-align:middle;margin-right:6px;object-fit:contain;background:var(--line);border-radius:3px}
.tint tr.fav td,.tint .card.fav{background:var(--fav)}.tint tr.dup td,.tint .card.dup{background:var(--dup)}
.tint tr.pl td,.tint .card.pl{background:var(--pl)}.tint tr.un td,.tint .card.un{background:var(--un)}
.badges{display:block}.badges i{display:inline-block;font:normal 11px system-ui,sans-serif;border:1px solid var(--line);border-radius:4px;padding:0 4px;margin:2px 3px 0 0}
.tint .badges{display:none}.tint .card .badges{display:block}
body:not(.tint) tr.fav td:first-child,body:not(.tint) .card.fav{border-left:4px solid var(--fav-edge)}
body:not(.tint) tr.dup td:first-child,body:not(.tint) .card.dup{border-left:4px solid var(--dup-edge)}
body:not(.tint) tr.pl td:first-child,body:not(.tint) .card.pl{border-left:4px solid var(--pl-edge)}
body:not(.tint) tr.un td:first-child,body:not(.tint) .card.un{border-left:4px solid var(--un-edge)}
#cards{display:grid;gap:8px;grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr))}
#cards.grid{grid-template-columns:repeat(auto-fill,minmax(140px,1fr))}
.card{display:flex;gap:10px;padding:9px;background:var(--card);border:1px solid var(--line);border-radius:10px;min-width:0;overflow-wrap:anywhere}
.card h2{font-size:15px;margin:0}.card>div:last-child{min-width:0}
.card .d{-webkit-line-clamp:2;font-size:13px}.card .d.open{display:block}
.cover{width:64px;height:90px;flex:none;border-radius:6px;background:var(--line);display:grid;place-items:center;font-weight:700;font-size:20px;overflow:hidden}
.cover img{width:100%;height:100%;object-fit:contain;min-height:0}
.grid .card{flex-direction:column;gap:6px}.grid .cover{width:100%;height:auto;aspect-ratio:3/4;font-size:34px}.grid .d,.grid .dev{display:none}
@media screen and (max-width:700px){table{min-width:__PHONEW__px}.stats{width:100%}.stats button{flex:1;min-width:0;height:auto;padding:2px;font-size:11px}.stats b{display:block;margin:0;font-size:14px}}
@media print{
:root:root:root{--bg:#fff;--card:#fff;--ink:#000;--mute:#444;--line:#bbb;--acc:#000;color-scheme:light}
*{-webkit-print-color-adjust:exact;print-color-adjust:exact}
.js .js-only,.js-only,#panel,#cards,#none{display:none!important}
#tbl{display:block!important;max-height:none!important;overflow:visible;border:0}
table{min-width:0;font-size:8pt}th,td,.tt{position:static}th{white-space:normal}
}
</style></head><body class="tint"><main>
<div id="bar">
<h1 title="Generated __DATE__">__TITLE__</h1>
<p class="m static">Generated __DATE__: __SUMMARY__</p>
<div class="stats js-only">__STATS__</div>
<input type="search" id="q" class="js-only" placeholder="Search" aria-label="Search">
<select id="sort" class="js-only" aria-label="Sort"><option value="sn:1">Export order</option><option value="" hidden>Sorted by column</option><option value="title:1">Title A to Z</option><option value="release_date:-1">Newest first</option><option value="release_date:1">Oldest first</option><option value="user_rating:-1">Highest rated</option></select>
<button type="button" id="more" class="js-only" aria-expanded="false" aria-controls="panel">Filters</button>
<div class="seg js-only"><button type="button" data-view="table" aria-pressed="true">Table</button><button type="button" data-view="rows" aria-pressed="false">Rows</button><button type="button" data-view="grid" aria-pressed="false">Grid</button></div>
<div class="seg js-only"><button type="button" id="tint" aria-pressed="true" title="Row tints">Tints</button><button type="button" id="theme" title="Light or dark">Theme</button><button type="button" id="print">Print</button></div>
<button type="button" id="clear" class="js-only" hidden>Clear filters</button>
<p class="m js-only" id="count" aria-live="polite">Showing __TOTAL__ of __TOTAL__</p>
</div>
<div id="panel" hidden>__SELECTS__
<input type="number" id="rmin" min="0" max="100" placeholder="Min rating" aria-label="Minimum rating, out of 100">
<input type="number" id="y1" placeholder="From year" aria-label="Released from year">
<input type="number" id="y2" placeholder="To year" aria-label="Released up to year">
</div>
<div id="tbl" class="wrapbox"><table><colgroup>__COLS__</colgroup><thead><tr>__HEAD__</tr></thead><tbody>
__ROWS__
</tbody></table></div>
<div id="cards" hidden></div>
<p id="none" hidden>No games match. Use Clear filters to see them all.</p>
</main>
<script>__SCRIPT__</script>
</body></html>
"""

_SCRIPT = r"""
(function(){
var $=function(s){return document.querySelector(s)},all=function(s){return Array.prototype.slice.call(document.querySelectorAll(s))};
document.documentElement.className='js';
var body=$('tbody'),cards=$('#cards'),heads=all('th');
var games=all('tbody tr').map(function(tr,i){
  var d=tr.dataset,g={tr:tr,sn:i,d:d,flags:(d.s||'').split(' ')};
  g.text=(tr.textContent+' '+[d.t,d.v,d.g,d.mo,d.th,d.pp,d.dev,d.dr,d.sc,d.desc].join(' ')).toLowerCase();
  return g;
});
var shown=games.slice(),view='table',status='All',sortKey='sn',sortDir=1,timer;
var selects=all('select[data-f]');
selects.forEach(function(s){
  var seen={};
  games.forEach(function(g){(g.d[s.dataset.f]||'').split('|').forEach(function(v){if(v)seen[v]=1})});
  var values=Object.keys(seen).sort(function(a,b){return a.localeCompare(b)});
  values.forEach(function(v){s.add(new Option(v,v))});
  s.hidden=!values.length;
});
function el(tag,cls,text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
function placeholder(box,name){box.textContent=(name||'?').split(/\s+/).slice(0,3).map(function(w){return w.charAt(0)}).join('')}
function card(g){
  if(g.card)return g.card;
  var d=g.d,a=el('article','card '+g.tr.className),box=el('div','cover'),info=el('div');
  var th=g.tr.querySelector('img.th'),src=d.cover||(th&&th.getAttribute('src'));
  if(src){var img=el('img');img.loading='lazy';img.alt='';img.onerror=function(){placeholder(box,d.t)};img.src=src;box.appendChild(img)}
  else placeholder(box,d.t);
  info.appendChild(el('h2','',(d.t||'Untitled')+(d.v?' ('+d.v+')':'')));
  info.appendChild(el('p','m',[(d.g||'').split('|').join(', '),d.y,d.r?'rated '+d.r:''].filter(Boolean).join(', ')));
  if(d.dr)info.appendChild(el('p','m','Drive '+d.dr));
  if(d.dev)info.appendChild(el('p','m dev',d.dev.split('|').join(', ')));
  var badges=el('span','badges');g.flags.forEach(function(f){badges.appendChild(el('i','',f))});info.appendChild(badges);
  var full=g.tr.querySelector('.d'),text=full?full.textContent:d.desc;
  if(text){var p=el('p','d',text);p.tabIndex=0;info.appendChild(p)}
  a.appendChild(box);a.appendChild(info);
  return g.card=a;
}
function sortValue(g,key){
  if(key==='sn')return g.sn;
  if(key==='title')return (g.d.t||'').toLowerCase();
  if(key==='release_date')return g.d.date?+g.d.date:'';
  if(key==='user_rating')return g.d.r?+g.d.r:'';
  var i=heads.findIndex(function(h){return h.dataset.k===key});
  var t=i<0?'':g.tr.cells[i].textContent.trim();
  return t==='none'?'':t.toLowerCase();
}
function order(){
  var keyed=games.map(function(g){return [sortValue(g,sortKey),g]});
  keyed.sort(function(a,b){
    var x=a[0],y=b[0];
    if(x===''||y==='')return (x==='')-(y==='')||a[1].sn-b[1].sn; /* missing last */
    var c=typeof x==='number'?x-y:x.localeCompare(y,undefined,{numeric:true});
    return c*sortDir||a[1].sn-b[1].sn;
  });
  shown=keyed.map(function(k){return k[1]});
  var f=document.createDocumentFragment();shown.forEach(function(g){f.appendChild(g.tr)});body.appendChild(f);
  heads.forEach(function(h){
    if(h.dataset.k===sortKey)h.setAttribute('aria-sort',sortDir>0?'ascending':'descending');else h.removeAttribute('aria-sort');
  });
}
function draw(){
  var q=$('#q').value.trim().toLowerCase(),min=parseFloat($('#rmin').value),y1=parseInt($('#y1').value,10),y2=parseInt($('#y2').value,10);
  var picked=selects.filter(function(s){return s.value}),n=0,f=document.createDocumentFragment();
  shown.forEach(function(g){
    var d=g.d,y=+d.y;
    var ok=(status==='All'||g.flags.indexOf(status)>=0)&&(!q||g.text.indexOf(q)>=0)
      &&picked.every(function(s){return (d[s.dataset.f]||'').split('|').indexOf(s.value)>=0})
      &&(isNaN(min)||(d.r&&+d.r>=min))&&(isNaN(y1)||(y&&y>=y1))&&(isNaN(y2)||(y&&y<=y2));
    g.tr.hidden=!ok;
    if(ok)n++;
    if(view!=='table'){var c=card(g);c.hidden=!ok;f.appendChild(c)}
  });
  cards.appendChild(f);
  cards.className=view==='grid'?'grid':'';
  cards.hidden=view==='table'||!n;
  $('#tbl').hidden=view!=='table'||!n;
  $('#none').hidden=!!n;
  $('#count').textContent='Showing '+n+' of '+games.length;
  var active=picked.length+['#rmin','#y1','#y2'].filter(function(i){return $(i).value}).length;
  $('#more').textContent='Filters'+(active?' ('+active+')':'');
  $('#clear').hidden=!(active||q||status!=='All');
  fit();
}
function fit(){
  var t=$('#tbl');if(t.hidden)return;
  var top=t.getBoundingClientRect().top+window.pageYOffset;
  t.style.maxHeight=Math.max(320,window.innerHeight-top-10)+'px';
}
window.addEventListener('resize',fit);
$('#more').onclick=function(){
  var p=$('#panel');p.hidden=!p.hidden;this.setAttribute('aria-expanded',!p.hidden);fit();
};
function sortBy(key,dir){sortKey=key;sortDir=dir;order();draw()}
function press(buttons,on){buttons.forEach(function(b){b.setAttribute('aria-pressed',b===on)})}
all('[data-status]').forEach(function(b){b.onclick=function(){status=b.dataset.status;press(all('[data-status]'),b);draw()}});
all('[data-view]').forEach(function(b){b.onclick=function(){view=b.dataset.view;press(all('[data-view]'),b);draw()}});
all('#q,#rmin,#y1,#y2').forEach(function(i){i.oninput=function(){clearTimeout(timer);timer=setTimeout(draw,200)}});
selects.forEach(function(s){s.onchange=draw});
$('#sort').onchange=function(){if(!this.value)return;var v=this.value.split(':');sortBy(v[0],+v[1])};
heads.forEach(function(h){
  h.onclick=function(){sortBy(h.dataset.k,sortKey===h.dataset.k?-sortDir:1);$('#sort').value=''};
  h.onkeydown=function(e){if(e.key==='Enter')h.onclick()};
});
$('#tint').onclick=function(){this.setAttribute('aria-pressed',document.body.classList.toggle('tint'))};
$('#theme').onclick=function(){var r=document.documentElement;r.setAttribute('data-theme',getComputedStyle(r).colorScheme==='dark'?'light':'dark')};
$('#print').onclick=function(){window.print()};
$('#clear').onclick=function(){
  status='All';press(all('[data-status]'),$('[data-status=All]'));
  all('#q,#rmin,#y1,#y2').concat(selects).forEach(function(i){i.value=''});draw();
};
fit();
function toggle(e){if(e.target.classList.contains('d')&&(!e.key||e.key==='Enter'))e.target.classList.toggle('open')}
document.addEventListener('click',toggle);document.addEventListener('keydown',toggle);
})();
"""
