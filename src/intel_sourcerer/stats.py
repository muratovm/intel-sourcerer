"""Yearly first-read activity, displayed in Toronto local time."""

from .http_common import display_timezone
from .templates import render_template
from .timed_reading import session_stats_data, render_session_stats_data
from collections import Counter, defaultdict
from html import escape
from urllib.parse import urlencode
from datetime import datetime, timedelta


def stats_data(db):
    return {
        "reads": [row[0] for row in db.execute("SELECT read_at FROM article_reads")],
        "read_articles": [
            dict(row) for row in db.execute(
                "SELECT r.read_at, a.url, a.title, s.name AS publisher "
                "FROM article_reads r JOIN articles a ON a.url=r.article_url "
                "LEFT JOIN sources s ON s.id=a.source_id ORDER BY r.read_at DESC, a.title"
            )
        ],
        "timing": session_stats_data(db),
    }


def render_stats(db, now=None):
    return render_stats_data(stats_data(db), now)


def render_stats_section(data, now=None):
    """Build the heatmap from data provided by the backend."""
    zone = display_timezone()
    today = (now or datetime.now(zone)).astimezone(zone).date()
    counts = Counter()
    undated = 0
    for read_at in data["reads"]:
        if not read_at:
            undated += 1
            continue
        day = (
            datetime.fromisoformat(read_at.replace("Z", "+00:00"))
            .astimezone(zone)
            .date()
        )
        if day.year == today.year and day <= today:
            counts[day] += 1
    articles_by_day = defaultdict(list)
    for article in data.get("read_articles", []):
        if not article.get("read_at"):
            continue
        read_day = datetime.fromisoformat(article["read_at"].replace("Z", "+00:00")).astimezone(zone).date()
        if read_day.year == today.year and read_day <= today:
            articles_by_day[read_day].append(article)
    timing_by_day = defaultdict(list)
    for session in data["timing"]["sessions"]:
        if not session.get("finished_at") or session.get("elapsed_seconds", 0) <= 0:
            continue
        finished_day = datetime.fromisoformat(session["finished_at"].replace("Z", "+00:00")).astimezone(zone).date()
        timing_by_day[finished_day].append(session)
    day_panels = []
    start = today.replace(month=1, day=1)
    end = start.replace(year=start.year + 1)
    first = start - timedelta(days=start.weekday())
    cells = []
    months = []
    weeks = ((end - first).days + 6) // 7
    day = first
    while day < end or day.weekday() != 0:
        valid = start <= day < end
        future = day > today
        value = counts[day] if valid else 0
        level = (
            0
            if not value
            else 1
            if value == 1
            else 2
            if value <= 3
            else 3
            if value <= 6
            else 4
        )
        label = (
            f"{day.isoformat()}: {value} article"
            + ("" if value == 1 else "s")
            + " read"
        )
        if future:
            label = f"{day.isoformat()}: upcoming day"
        cells.append(
            render_template(
                "stats/day.html",
                tag="a" if valid and not future else "span",
                day_link=f'href="#reads-{day.isoformat()}"' if valid and not future else "",
                level=level,
                day_class=" outside" if not valid else " future" if future else "",
                label=label,
                label2=label,
                tab_index=0 if valid and (not future) else -1,
            )
        )
        if valid and not future:
            items = []
            for article in articles_by_day[day]:
                link = escape('/?' + urlencode({'open': article['url']}), quote=True)
                items.append(render_template(
                    "stats/read-article.html", link=link,
                    title=escape(article['title']), publisher=escape(article.get('publisher') or 'Saved article'),
                ))
            sessions = timing_by_day[day]
            seconds = sum(session["elapsed_seconds"] for session in sessions)
            words = sum(session["word_count"] for session in sessions)
            speed = (
                f"Average reading speed: {round(words * 60 / seconds):,} words/min"
                if seconds else "Average reading speed: not available"
            )
            timing_detail = (
                f"{len(sessions)} completed timed session{'' if len(sessions) == 1 else 's'} · "
                f"{words:,} words · {seconds / 60:.1f} active minutes, including note-taking"
                if sessions else "Complete a reading timer to track your pace. Articles marked read without a timer aren't included."
            )
            day_panels.append(render_template(
                "stats/read-day.html", day=day.isoformat(),
                heading=day.strftime('%B %d, %Y'),
                speed=speed, timing_detail=timing_detail,
                count=f"{value} article{'' if value == 1 else 's'} finished",
                articles='<ul class="heat-read-list">' + ''.join(items) + '</ul>' if items else '<p class="muted">No articles finished on this day.</p>',
            ))
        if valid and day.day == 1:
            months.append(((day - first).days // 7, day.strftime("%b")))
        day += timedelta(days=1)
    month_cells = []
    for index, (column, label) in enumerate(months):
        next_column = months[index + 1][0] if index + 1 < len(months) else weeks
        month_cells.append(
            render_template(
                "stats/month.html",
                week_span=next_column - column,
                label=label,
            )
        )
    total = sum(counts.values())
    return render_template(
        "stats/content.html",
        today_year=today.year,
        total_label=f"{total} article{'' if total == 1 else 's'} read",
        active_days_label=f"{len(counts)} active day{'' if len(counts) == 1 else 's'}",
        timezone_label=zone.key,
        month_labels="".join(month_cells),
        today_year2=today.year,
        day_cells="".join(cells),
        day_panels="".join(day_panels),
        undated_label=(
            "1 previously read article has no recorded read date and is"
            if undated == 1
            else f"{undated} previously read articles have no recorded read date and are"
        ),
        timed_sessions=render_session_stats_data(
            data["timing"]["sessions"], data["timing"]["abandoned"]
        ),
    )


def render_stats_data(data, now=None):
    """The stats as a page of their own, for when there are no accounts to show them under."""
    return render_template("stats/index.html", stats=render_stats_section(data, now))
