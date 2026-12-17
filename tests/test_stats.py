from datetime import datetime, timezone
from intel_sourcerer.storage import connect_database, save_source, save_article
from intel_sourcerer.config import PublisherSource
from intel_sourcerer.feeds import Article
from intel_sourcerer.stats import render_stats


def test_first_read_history_and_toronto_date(tmp_path):
    db=connect_database(tmp_path/'stats.db')
    source=PublisherSource('test','Test','https://example.com','ai_lab')
    save_source(db,source)
    article=Article('Test','Report','https://example.com/report','1',datetime.now(timezone.utc),None,None,'')
    save_article(db,source.id,article,content='Body',error=None,reason='test',discovered_at='today')
    db.execute('UPDATE articles SET is_read=1')
    assert db.execute('SELECT count(*) FROM article_reads').fetchone()[0]==1
    db.execute("UPDATE article_reads SET read_at='2026-10-02T02:00:00Z'")
    db.execute('UPDATE articles SET is_read=0')
    db.execute('UPDATE articles SET is_read=1')
    page=render_stats(db,datetime(2026,10,2,12,tzinfo=timezone.utc))
    assert '2026-10-01: 1 article read' in page
    assert '1 article read · 1 active day' in page
    assert 'America/Toronto' in page
    assert db.execute('SELECT count(*) FROM article_reads').fetchone()[0]==1


def test_stats_displays_configured_timezone(tmp_path, monkeypatch):
    monkeypatch.setenv('INTEL_TIMEZONE', 'UTC')
    db = connect_database(tmp_path / 'stats_tz.db')
    page = render_stats(db, datetime(2026, 10, 2, 12, tzinfo=timezone.utc))
    assert '· UTC' in page and 'America/Toronto' not in page


def test_heatmap_links_to_finished_articles(tmp_path):
    from bs4 import BeautifulSoup
    db = connect_database(tmp_path / 'daily.db')
    source = PublisherSource('daily', 'Research & News', 'https://example.com', 'ai_lab')
    save_source(db, source)
    article = Article('Research', '<Report>', 'https://example.com/report?a=1&b=2', '1', datetime.now(timezone.utc), None, None, '')
    save_article(db, source.id, article, content='Body', error=None, reason='test', discovered_at='today')
    db.execute('UPDATE articles SET is_read=1')
    db.execute("UPDATE article_reads SET read_at='2026-10-02T02:00:00Z'")
    page = BeautifulSoup(render_stats(db, datetime(2026, 10, 2, 12, tzinfo=timezone.utc)), 'html.parser')
    cell = page.select_one('a.heat-day[href="#reads-2026-10-01"]')
    assert cell and '1 article read' in cell['aria-label']
    panel = page.select_one('#reads-2026-10-01')
    assert panel.select_one('li a').get_text() == '<Report>'
    assert 'open=https%3A%2F%2Fexample.com%2Freport%3Fa%3D1%26b%3D2' in panel.select_one('li a')['href']
    assert panel.select_one('li span').get_text() == 'Research & News'
    assert not page.select_one('a.heat-day[href="#reads-2026-10-03"]')
    assert not page.select_one('#reads-2026-10-02 li')
    db.close()


def test_daily_average_speed_weights_active_time_and_uses_local_finish_day():
    from bs4 import BeautifulSoup
    from intel_sourcerer.stats import render_stats_data
    data = {'reads': [], 'read_articles': [], 'timing': {'abandoned': 0, 'sessions': [
        {'finished_at': '2026-10-02T01:00:00Z', 'word_count': 1000, 'elapsed_seconds': 300,
         'title': 'One', 'target_seconds': 300, 'estimated_seconds': 300},
        {'finished_at': '2026-10-02T02:00:00Z', 'word_count': 1000, 'elapsed_seconds': 600,
         'title': 'Two', 'target_seconds': 600, 'estimated_seconds': 300},
    ]}}
    page = BeautifulSoup(render_stats_data(data, datetime(2026, 10, 2, 12, tzinfo=timezone.utc)), 'html.parser')
    panel = page.select_one('#reads-2026-10-01')
    assert '133 words/min' in panel.get_text()
    assert '2 completed timed sessions' in panel.get_text()
    assert '15.0 active minutes' in panel.get_text()
    assert 'not available' in page.select_one('#reads-2026-10-02').get_text()
