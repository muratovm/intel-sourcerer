"""Regression tests from the parse-quality sweep over the stored library (2026-12)."""
from bs4 import BeautifulSoup

from intel_sourcerer.content import arrange_media, drop_above_title, extract_article, render_article_html

BODY = '<p>' + 'Threat actors abused remote management tools to keep persistent access. ' * 8 + '</p>'


def reader(html, title=''):
    clean, _, media = extract_article('<article>' + html + '</article>', 'https://example.com/post')
    soup = BeautifulSoup(render_article_html(clean), 'html.parser')
    drop_above_title(soup, title)
    return arrange_media(soup, title, 'https://example.com/post'), media


def test_section_h1_does_not_swallow_the_text_above_it():
    soup, _ = reader(BODY + '<h1>IoC Table</h1><p>evil[.]com</p>', 'The Tale of Two Ransom Notes')
    assert 'Threat actors abused' in soup.get_text()
    assert soup.find('h1') is None
    assert soup.find('h2').get_text() == 'IoC Table'


def test_title_h1_and_kicker_still_go():
    soup, _ = reader('<p>Research</p><h1>The Tale of Two Ransom Notes</h1>' + BODY, 'The Tale of Two Ransom Notes')
    assert 'Research' not in soup.get_text()
    assert 'Tale of Two' not in soup.get_text()
    assert 'Threat actors abused' in soup.get_text()


def test_br_inside_pre_becomes_lines():
    soup, _ = reader(BODY + '<pre>evil[.]com<br>bad[.]net<br>10.0.0[.]1</pre>')
    assert soup.find('pre').get_text().split('\n') == ['evil[.]com', 'bad[.]net', '10.0.0[.]1']


def test_code_viewer_line_numbers_are_dropped():
    lines = ''.join(f'<div><span>{n}</span><div>{code}</div></div>' for n, code in [(1, 'x = 1'), (2, 'y = x + 1')])
    soup, _ = reader(BODY + f'<pre>{lines}</pre>')
    assert soup.find('pre').get_text().strip().split('\n') == ['x = 1', 'y = x + 1']


def test_same_picture_in_two_sizes_is_kept_once():
    _, media = reader(
        '<img src="https://cdn.example.com/content/images/2026/10/volta.jpg" alt="Volta loader chain">'
        + BODY
        + '<img src="https://cdn.example.com/content/images/size/w1200/2026/10/volta.webp?w=3840" alt="Volta loader chain">'
    )
    assert len(media) == 1


def test_theme_art_and_avatars_are_not_media():
    _, media = reader(
        '<img src="https://example.com/wp-content/themes/blog/images/single-bg.jpg" alt="">'
        '<img class="avatar photo" src="https://example.com/uploads/company_mark.png" alt="Author">'
        + BODY
        + '<img src="https://example.com/uploads/attack-chain.png" alt="Attack chain">'
    )
    assert [m['description'] for m in media] == ['Attack chain']


def test_figure_label_is_not_repeated():
    soup, _ = reader(
        BODY + '<h3>Figure 1</h3><figure><img src="https://example.com/fig1.png" alt="Figure 1">'
        '<figcaption>Figure 1</figcaption></figure>' + BODY
    )
    assert soup.get_text(' ').split().count('1') == 1


def test_date_and_permalink_between_title_and_body_go():
    soup, _ = reader('<h1>Sparrow Framework</h1><p>November 10, 2026</p><p>https://example.com/post</p>' + BODY, 'Sparrow Framework')
    assert 'November 10' not in soup.get_text()
    assert 'https://example.com/post' not in soup.get_text()
    assert 'Threat actors abused' in soup.get_text()


def test_parse_quality_counts_leftovers_and_skips_designed_repeats():
    from intel_sourcerer.parse_quality import article_issues, render_parse_quality

    html = (
        '<p></p><p>Same line</p><p>Same line</p>'
        '<table><tr><td>3/25/2024</td><td>3/25/2024</td></tr></table>'
        '<pre>1response = x\n2  model="a",\n3)</pre><pre>383: sub a\n384:   b\n385: }</pre>'
    )
    media = [
        {'kind': 'image', 'url': 'https://cdn.example.com/a/volta.jpg', 'description': 'Loader'},
        {'kind': 'image', 'url': 'https://cdn.example.com/a/size/w1200/volta.webp', 'description': 'Loader'},
        {'kind': 'image', 'url': 'https://example.com/uploads/microsoft_logo-300x300.png', 'description': 'No description supplied'},
    ]
    found = article_issues(html, media)
    assert (found['empty'], found['repeated'], found['line_numbers']) == (1, 1, 1)
    assert (found['dup_image'], found['chrome_image'], found['no_description']) == (1, 1, 1)
    panel = render_parse_quality({'Example <Labs>': {'articles': 2, 'clean': 1, 'words': 900, 'issues': found}})
    assert '1 of 2 saved articles (50%)' in panel and 'Example &lt;Labs&gt;' in panel


def test_hero_at_two_addresses_with_the_same_description_is_kept_once():
    alt = 'Collage illustration of a duck in flight crossing from blue paper onto grid paper.'
    _, media = reader(
        f'<img src="https://assets.example.com/aaa.jpg" alt="{alt}"><img src="https://assets.example.com/bbb.jpg?w=2560" alt="{alt}">'
        + BODY
        + '<img src="https://assets.example.com/c1.png" alt="Excess success rate vs. cost, chart one of two in this section">'
        + BODY
        + '<img src="https://assets.example.com/c2.png" alt="Excess success rate vs. cost, chart one of two in this section">'
    )
    assert [m['url'].rsplit('/', 1)[-1] for m in media] == ['aaa.jpg', 'c1.png', 'c2.png']
