from dataclasses import replace
from pathlib import Path
from datetime import datetime, timezone
from intel_sourcerer.config import PublisherSource
from intel_sourcerer.feeds import Article
from intel_sourcerer.importer import listing_articles, relevance_reason, selection_reason, in_window
from intel_sourcerer.storage import connect_database, save_article, save_source

SOURCE=PublisherSource('anthropic','Anthropic','https://www.anthropic.com/threat-intelligence','ai_lab')


def test_listing_dates_and_navigation():
    html='''<a href="/news/report"><h2>Cyber report</h2><time>Sep 10, 2026</time></a><a href="/news/unknown">No date</a><a href="https://elsewhere.com/report"><time>Sep 10, 2026</time></a>'''
    articles=listing_articles(html,SOURCE,SOURCE.parent_url)
    assert len(articles)==1
    assert articles[0].url=='https://www.anthropic.com/news/report'
    assert articles[0].published_at==datetime(2026,9,10,4,tzinfo=timezone.utc)


def test_relevance_excludes_incidental_security():
    a=Article('OpenAI','DevDay 2026 Recap','https://example.com/a','a',None,None,None,'Cybersecurity announcements')
    assert relevance_reason(a) is None
    assert relevance_reason(replace(a,title='Disrupting malicious activity'))
    assert relevance_reason(replace(a,title='Retail productivity',summary_html='')) is None
    assert relevance_reason(replace(a,title='Java4Shell (CVE-2026-114938): Post-Exploitation Activity',summary_html=''))
    assert relevance_reason(replace(a,title='Hidden in the Weights: Supply Chain Risk from Backdoored LoRA Models',summary_html=''))
    assert relevance_reason(replace(a,title='CrowdStrike Named a Leader in 2026 Gartner MQ',summary_html='Cybersecurity')) is None


def test_idempotent_import_preserves_good_content_after_fetch_failure(tmp_path):
    db=connect_database(tmp_path/'articles.sqlite3')
    save_source(db,SOURCE)
    a=Article('Anthropic','Cyber report','https://example.com/a','a',datetime(2026,9,10,tzinfo=timezone.utc),None,None,'Summary')
    assert save_article(db,SOURCE.id,a,content='Full text',error=None,reason='cyber',discovered_at='first')
    assert not save_article(db,SOURCE.id,a,content=None,error='403',reason='cyber',discovered_at='second')
    row=db.execute('SELECT * FROM articles').fetchone()
    assert row['content_text']=='Full text'
    assert row['content_status']=='full_text'
    assert row['discovered_at']=='first'
    assert db.execute('SELECT COUNT(*) FROM articles').fetchone()[0]==1
    db.close()


def test_date_window_excludes_old_future_and_undated_articles():
    since=datetime(2026,9,1,4,tzinfo=timezone.utc)
    until=datetime(2026,10,1,23,tzinfo=timezone.utc)
    a=Article('OpenAI','Cyber report','https://example.com/a','a',since,None,None,'')
    assert in_window(a,since,until)
    assert in_window(replace(a,published_at=until),since,until)
    assert not in_window(replace(a,published_at=None),since,until)
    assert not in_window(replace(a,published_at=datetime(2026,8,31,tzinfo=timezone.utc)),since,until)
    assert not in_window(replace(a,published_at=datetime(2026,10,2,tzinfo=timezone.utc)),since,until)


def test_read_status_defaults_unread_and_survives_reimport(tmp_path):
    db=connect_database(tmp_path/'articles.sqlite3')
    save_source(db,SOURCE)
    a=Article('Anthropic','Cyber report','https://example.com/read','read',datetime(2026,9,10,tzinfo=timezone.utc),None,None,'Summary')
    args=dict(content='Full text',error=None,reason='cyber',discovered_at='first')
    save_article(db,SOURCE.id,a,**args)
    assert db.execute('SELECT is_read FROM articles').fetchone()[0]==0
    db.execute('UPDATE articles SET is_read=1 WHERE url=?',(a.url,))
    save_article(db,SOURCE.id,a,**args)
    assert db.execute('SELECT is_read FROM articles').fetchone()[0]==1
    db.close()


def test_import_attempts_every_enabled_source_type(tmp_path,monkeypatch):
    import asyncio
    import intel_sourcerer.importer as importer
    from intel_sourcerer.feeds import FeedResult
    sources=[PublisherSource('vendor','Vendor','https://example.com','security_vendor','https://example.com/rss'),PublisherSource('unsupported','Other','https://example.com','government'),PublisherSource('disabled','Disabled','https://example.com','ai_lab',enabled=False)]
    monkeypatch.setattr(importer,'load_sources',lambda _:sources)
    calls=[]
    async def fetch(client,feed,cache=None):
        calls.append(feed.name)
        return FeedResult(feed,[])
    monkeypatch.setattr(importer,'fetch_feed',fetch)
    report=asyncio.run(importer.import_articles('unused',tmp_path/'all.db',datetime(2026,9,1,tzinfo=timezone.utc),datetime(2026,10,1,tzinfo=timezone.utc)))
    assert calls==['Vendor']
    assert [s['id'] for s in report['sources']]==['vendor','unsupported']
    assert any('unsupported: no listing adapter' in error for error in report['errors'])


def test_real_listing_markup_pairs_dates_with_title_links():
    html=(Path(__file__).parent/'fixtures'/'anthropic_listing.html').read_text()
    articles={a.url.replace('https://www.anthropic.com',''):a for a in listing_articles(html,SOURCE,SOURCE.parent_url)}
    assert len(articles)==8
    assert not any(url in articles for url in ['/news/security','/news/announcements','/news/partnerships'])
    assert all(a.title and a.published_at for a in articles.values())
    assert '/threat-intelligence-report-september-2026' in articles
    assert '/news/ai-for-science-expands-foundations-research-institutions' in articles
    row=articles['/news/ai-for-science-expands-foundations-research-institutions']
    assert row.title=='AI for Science expands to foundations and research institutions'
    assert row.published_at==datetime(2026,10,28,4,tzinfo=timezone.utc)


def test_date_beside_a_list_of_titles_is_not_guessed():
    html='<section><time>Oct 1, 2026</time><div><a href="/news/one"><h3>One</h3></a></div><div><a href="/news/two"><h3>Two</h3></a></div></section>'
    assert listing_articles(html,SOURCE,SOURCE.parent_url)==[]


def test_repeated_article_keeps_the_copy_with_a_summary():
    html='<div><time>Oct 1, 2026</time><a href="/news/one"><h3>One</h3></a></div><div><time>Oct 1, 2026</time><a href="/news/one"><h3>One</h3></a><p>Summary</p></div>'
    articles=listing_articles(html,SOURCE,SOURCE.parent_url)
    assert len(articles)==1 and 'Summary' in articles[0].summary_html


def test_frontier_red_team_skips_keyword_filter():
    team=PublisherSource('anthropic-frontier-red-team','Anthropic Frontier Red Team','https://www.anthropic.com/research/team/frontier-red-team','ai_lab')
    a=Article('Anthropic','Claude reveals ECDSA curve origins','https://example.com/a','a',None,None,None,'')
    assert selection_reason(a,team)
    assert selection_reason(a,SOURCE) is None
    assert selection_reason(replace(a,title='Cyber report'),SOURCE)


def test_unplanned_failures_stay_with_their_source_or_article(tmp_path,monkeypatch):
    import asyncio
    import intel_sourcerer.importer as importer
    from intel_sourcerer.feeds import FeedResult
    sources=[PublisherSource('broken','Broken','https://broken.example','security_vendor','https://broken.example/rss'),PublisherSource('vendor','Vendor','https://example.com','security_vendor','https://example.com/rss')]
    monkeypatch.setattr(importer,'load_sources',lambda _:sources)
    post=Article('Vendor','Ransomware campaign targets banks','https://example.com/post','post',datetime(2026,9,10,tzinfo=timezone.utc),None,None,'Ransomware intrusion details')
    async def fetch(client,feed,cache=None):
        if feed.name=='Broken':raise RuntimeError('parser fell over')
        return FeedResult(feed,[post])
    async def page(client,url):raise AttributeError('page shape changed')
    monkeypatch.setattr(importer,'fetch_feed',fetch)
    monkeypatch.setattr(importer,'polite_get',page)
    report=asyncio.run(importer.import_articles('unused',tmp_path/'all.db',datetime(2026,9,1,tzinfo=timezone.utc),datetime(2026,10,1,tzinfo=timezone.utc)))
    assert [s['id'] for s in report['sources']]==['broken','vendor']
    assert 'broken: RuntimeError: parser fell over' in report['errors']
    assert report['sources'][1]['inserted']==1 and report['sources'][1]['metadata_only']==1
    db=connect_database(tmp_path/'all.db')
    assert db.execute('SELECT fetch_error FROM articles WHERE url=?',(post.url,)).fetchone()[0]=='AttributeError: page shape changed'
    assert db.execute('SELECT COUNT(*) FROM import_runs').fetchone()[0]==1
    db.close()


def test_title_keywords_rescue_lab_posts_the_global_keywords_miss():
    lab=PublisherSource('openai','OpenAI','https://openai.com','ai_lab','https://openai.com/rss',title_keywords=('security','cryptograph*'))
    post=Article('OpenAI','Joint statement on recent advances in cryptography','https://openai.com/p','p',datetime(2026,12,1,tzinfo=timezone.utc),None,None,'')
    filters={'is_custom':True,'include_keywords':['cyber'],'exclude_keywords':['named a leader']}
    assert selection_reason(post,lab,filters)=='Title keyword for OpenAI: cryptography'
    assert selection_reason(post,replace(lab,title_keywords=()),filters) is None
    assert selection_reason(replace(post,title='Securing the grid'),lab,filters) is None  # whole word only
    assert selection_reason(replace(post,title='OpenAI security named a leader'),lab,filters) is None  # excludes still win


def test_bad_title_keyword_is_rejected(tmp_path):
    import pytest
    from intel_sourcerer.config import load_sources
    path=tmp_path/'s.toml'
    path.write_text('schema_version = 1\n[[sources]]\nid = "x"\nname = "X"\nparent_url = "https://x.example"\nsource_type = "ai_lab"\ntitle_keywords = ["ran*som"]\n')
    with pytest.raises(ValueError, match="ran"):
        load_sources(path)


def test_scheduled_import_cli_uses_days_and_prints_one_summary(tmp_path,monkeypatch,capsys):
    import intel_sourcerer.importer as importer
    seen={}
    async def fake(config,database,since,until,**_):
        seen['days']=(until-since).days
        return {'since':since.isoformat(),'until':until.isoformat(),'errors':[],'paused':['cisa: paused. Trying again within the hour.'],
                'sources':[{'id':'openai','inserted':2,'already_saved':5,'excluded':[{'title':'x'}]},{'id':'metr','inserted':0,'already_saved':3,'excluded':0}]}
    monkeypatch.setattr(importer,'import_articles',fake)
    importer.main(['--days','14','--summary'])
    out=capsys.readouterr().out
    assert seen['days']==14
    assert '2 new, 8 already saved, 1 filtered out (openai 2)' in out
    assert '! cisa: paused' in out
