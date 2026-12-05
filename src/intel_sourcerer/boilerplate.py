"""Remove site furniture around an article: tag lists, share bars, related-article cards.

Rules match exact labels and link-only blocks, because a wrongly removed paragraph
is worse than a leftover tag list. Headings like "Related work" stay for that reason.
"""
import re

from bs4 import BeautifulSoup

HEADINGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
# Everything from one of these labels to the end of the page belongs to the site.
TAIL_LABELS = {
    'related', 'related articles', 'related posts', 'related reading', 'related stories',
    'related content', 'related blogs', 'related resources', 'you may also like',
    'you might also like', 'recommended', 'recommended for you', 'recommended reading',
    'read next', 'keep reading', 'more from this author', 'more articles', 'more posts',
    'more stories', 'latest posts', 'latest articles', 'explore', 'featured research', 'also see',
}
TAIL_PATTERN = re.compile(r'^((explore|discover|read|see) more\b.{0,30}(blogs?|posts?|articles?|stories|resources)|(get|sign up|subscribe)\b.{0,50}(inbox|newsletter|updates)|related\b.{0,30}\b(resources|posts|articles|research|threats))$')
# Post metadata the reader shows itself, as a label line with its value after it. Bylines stay.
META_LABELS = {
    'published', 'updated', 'last updated', 'date', 'read time', 'reading time', 'time to read',
    'category', 'categories', 'topics', 'tags', 'team', 'views', 'listen', 'share', 'region', 'industry', 'company size',
}
# The same as one short "Label: value" line.
META_LINE = re.compile(r'^(published|updated|last updated|read(ing)? time|views|region|industry|company size)\s*:\s*\S.{0,60}$', re.I)
# A teaser card's dateline: an optional date, then a reading time and nothing else.
CARD_DATELINE = re.compile(r'^([A-Z][a-z]+ \d{1,2}(, \d{4})?\s+)?\d+\s*min(ute)?s?\s+read$')
# A lone publication date or permalink above the body; the reader shows both.
DATE_LINE = re.compile(r'^((\w+day,?\s+)?[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4}|\d{1,2} [A-Z][a-z]{2,8}\.? \d{4}|\d{4}-\d{2}-\d{2})$')
BARE_URL = re.compile(r'^https?://\S+$')
# Bare buttons that open another page or jump within this one.
MORE_LINK = re.compile(r'^(read now|read more|learn more|continue reading|read the full (post|story|article))\W*$', re.I)
# A row of categories, like "• Threat Hunting & Intel • Research".
BULLET_TAGS = re.compile(r'^(•\s*[^•]{1,40}\s*){1,6}$')
# These sit anywhere: the label plus the list or short lines straight after it.
SECTION_LABELS = {
    'tags', 'tagged', 'tagged with', 'topics', 'related topics', 'popular topics',
    'categories', 'category', 'posted in', 'filed under', 'share', 'share this',
    'share this post', 'share this article', 'share this publication', 'share this entry', 'share on', 'follow', 'follow us',
    'content types', 'products and services', 'threats intelligence', 'related products',
    'table of contents', 'contents', 'on this page', 'in this article', 'in this post',
}
# Real names are worth keeping; only a one-word organisation credit is noise.
AUTHOR_LABELS = {'author', 'authors'}
# Real content that may follow site furniture, so a tail cut stops here.
KEEP_LABELS = {
    'footnotes', 'notes', 'references', 'bibliography', 'endnotes', 'sources',
    'acknowledgements', 'acknowledgments', 'appendix',
}
INLINE_TAG_LINE = re.compile(r'^(tags?|tagged( with)?|topics?|categor(y|ies)|posted in|filed under)\s*:', re.I)
CALL_TO_ACTION = re.compile(r'^(contact (us|mandiant|sales)\b.*|.*get a demo|request a demo|sign up.*|subscribe.*|view open roles|start building.{0,20}|join the community.{0,20})$', re.I)
# A sign-off heading that closes a vendor post, with its buttons after it.
SIGN_OFF = re.compile(r'^(join the new era of work|openai <3 startups|ready to get started\??|get started today)$', re.I)
SITE_LINK = re.compile(r'^(←\s*)?(back to .{1,40}|view more|see more|see all.{0,30}|view all.{0,30}|see .{1,40} posts)$', re.I)
KEEP_LINK = re.compile(r'^(read|download|watch|see|view|get)\b', re.I)
BACK_TO_TOP = re.compile(r'^[↑^\s]*(go up|back to top|scroll to top|to top)[↑^\s]*$', re.I)
AUTHOR_CARD_LINK = re.compile(r'^see (all )?posts by this author$', re.I)
VIEW_ALL_POSTS = re.compile(r',?\s*view all posts by this author', re.I)
CARD_META = re.compile(r'\b\d+[- ]min(ute)?s?[- ]read\b', re.I)
NEXT_ARTICLE = re.compile(r'\bNext:\s', re.I)
FEEDBACK = re.compile(r'^(was|is|did|how)\b.{0,30}\b(useful|helpful)$')
CRUMB_SEPARATOR = ('>', '/', '›', '»')
# Class and id names sites use for what surrounds an article, whole words only so "shared" isn't "share".
FURNITURE_NAME = re.compile(r'(^|[-_])(breadcrumbs?|sidebar|suggested[-_]content|(related|recent)[-_](posts?|articles?|content|blogs?|stories|threats?|resources)|more[-_]blogs|newsletter|cta[-_]module|social[-_]share|share[-_]buttons|feedback|back[-_]to[-_]top|aside[-_]box|cookies?[-_](notice|banner|consent)|popup|modal|lightbox|link[-_]?cards?|author[-_]+(overview|bio|box|card))($|[-_])', re.I)
# A named block this big, or holding real writing, is the article itself or a callout in it.
MAX_FURNITURE_SHARE = 0.3
LANGUAGES = {'english', 'español', 'espanol', 'français', 'deutsch', 'português', 'italiano', '中文', '日本語', '한국어', 'русский', 'العربية'}
# Above this share, the rules have likely misread the page, so it stays as it was.
MAX_REMOVED = 0.5
# A "Related" heading this far from the end is probably not the end of the page.
MAX_TAIL = 0.3
LONG_PARAGRAPH = 200


def _text(node):
    if hasattr(node, 'get_text'):
        return ' '.join(node.get_text(' ', strip=True).split())
    return ' '.join(str(node).split())


def _label(node):
    return re.sub(r'[^\w\s&]', '', _text(node).casefold()).strip()


def _is_block(node):
    return getattr(node, 'name', None) is not None or bool(str(node).strip())


def _blocks(root):
    return [node for node in root.contents if _is_block(node)]


def _is_label(node):
    return getattr(node, 'name', None) in HEADINGS | {'p', 'div'} and len(_text(node)) <= 60


def _link_only(node):
    """Every word in the block is a link, so it points elsewhere instead of saying anything."""
    if getattr(node, 'name', None) is None:
        return False
    text = _text(node)
    if not text:
        return False
    linked = ' '.join(_text(link) for link in node.find_all('a'))
    return len(''.join(linked.split())) >= len(''.join(text.split())) * 0.9


def _placeholder(node):
    return getattr(node, 'name', None) == 'blockquote' and _text(node).startswith(('Image placeholder:', 'Embedded media placeholder:', 'Video placeholder:'))


def _empty(node):
    if getattr(node, 'name', None) is None:
        return not str(node).strip()
    return not _text(node) and node.name not in {'br', 'hr', 'img', 'figure', 'video', 'audio', 'iframe'} and not node.find(['img', 'figure', 'video', 'audio', 'iframe'])


def _nav_list(node):
    """Site navigation: mostly short links, including nested menus."""
    if getattr(node, 'name', None) not in {'ul', 'ol'}:
        return False
    links = node.find_all('a')
    if len(links) < 5 or any(len(_text(link).split()) > 6 for link in links):
        return False
    linked = sum(len(''.join(_text(link).split())) for link in links)
    return linked >= len(''.join(_text(node).split())) * 0.6


def _is_tag_item(item):
    """A "Categories: x, y" entry in a byline; an icon placeholder may come first."""
    words = [child for child in item.find_all(recursive=False) if child.name != 'blockquote']
    return bool(words) and len(_text(item)) <= 300 and INLINE_TAG_LINE.match(_text(words[0])) is not None


def _short_link_list(node):
    if getattr(node, 'name', None) not in {'ul', 'ol'}:
        return False
    items = node.find_all('li', recursive=False)
    return bool(items) and all(_link_only(item) and len(_text(item).split()) <= 6 for item in items)


def _card(node):
    """A teaser for another article: a linked title with its own reading time."""
    return CARD_META.search(_text(node)) is not None and len(_text(node)) <= 300 and (_link_only(node) or bool(node.find('a')))


def _level(node):
    return int(node.name[1]) if getattr(node, 'name', None) in HEADINGS else None


def _section_end(blocks, start):
    """A label owns the list or links right after it, and never any prose."""
    end = start + 1
    while end < len(blocks):
        node = blocks[end]
        if _level(node) or _label(node) in KEEP_LABELS:
            break
        # Share bars and teaser cards hold plain text too; a tag list under "Topics" is all links.
        label = _label(blocks[start])
        any_list = label.startswith('share') or label in TAIL_LABELS
        is_list = node.name in {'ul', 'ol'} and len(_text(node)) <= 600 and (any_list or _link_only(node))
        is_links = node.name in {'p', 'div'} and _link_only(node) and len(_text(node)) <= 200
        blank_image = _placeholder(node) and 'No description supplied' in _text(node)
        if not (is_list or is_links or blank_image or _empty(node)):
            break
        end += 1
    return end


def _mark_sections(blocks, doomed):
    total = len(blocks)
    sizes = [len(_text(node)) for node in blocks]
    all_chars = sum(sizes) or 1
    for index, node in enumerate(blocks):
        if index in doomed or not hasattr(node, 'get_text') or not _is_label(node):
            continue
        label = _label(node)
        if label in AUTHOR_LABELS:
            following = blocks[index + 1] if index + 1 < total else None
            if following is not None and len(_text(following).split()) == 1 and not _level(following):
                doomed.update((index, index + 1))
        elif FEEDBACK.match(label):
            # A prompt and its answer buttons, which may each carry an icon.
            end = index + 1
            while end < total and (_placeholder(blocks[end]) or len(_text(blocks[end])) <= 30) and not _level(blocks[end]):
                end += 1
            doomed.update(range(index, end))
        elif label in SECTION_LABELS:
            end = _section_end(blocks, index)
            # A label followed by prose is a real section that happens to share the word.
            if end == index + 1 and end < total and not _level(blocks[end]) and _label(blocks[end]) not in KEEP_LABELS:
                continue
            doomed.update(range(index, end))
        elif label in TAIL_LABELS or TAIL_PATTERN.match(label):
            end = index
            while end < total and _label(blocks[end]) not in KEEP_LABELS:
                end += 1
            if (index + 1) / total >= 0.5 and sum(sizes[index:end]) / all_chars <= MAX_TAIL:
                doomed.update(range(index, end))
            else:
                end = _section_end(blocks, index)
                if end == index + 1 and end < total and not _level(blocks[end]):
                    continue
                doomed.update(range(index, end))
                if end < total and SITE_LINK.match(_text(blocks[end])):
                    doomed.add(end)


def _mark_above_title(blocks, doomed):
    """A site name or category above the title. A date or byline there stays, since it says something."""
    title = next((i for i, node in enumerate(blocks) if getattr(node, 'name', None) == 'h1'), None)
    if title is None or title > 4:
        return
    lines = [i for i in range(title) if i not in doomed and getattr(blocks[i], 'name', None) == 'p']
    for index in lines:
        text = _text(blocks[index])
        if len(text) > 40 or re.search(r'\d', text) or re.match(r'^by\b', text, re.I):
            return
    doomed.update(lines)


def _mark_lines(blocks, doomed):
    first_long = next((i for i, node in enumerate(blocks) if getattr(node, 'name', None) == 'p' and len(_text(node)) >= LONG_PARAGRAPH), len(blocks))
    # A date above the title stays (it can be the only date), one between title and body goes.
    title_at = next((i for i, node in enumerate(blocks[:first_long]) if getattr(node, 'name', None) == 'h1'), len(blocks))
    for index, node in enumerate(blocks):
        if index in doomed or not hasattr(node, 'get_text'):
            continue
        text = _text(node)
        if _empty(node):
            doomed.add(index)
        elif node.name == 'dl' and _meta_list(node):
            doomed.add(index)
        elif index < first_long and _is_label(node) and _label(node) in META_LABELS and node.name != 'div' or (node.name == 'dt' and _label(node) in META_LABELS):
            # The label, then its short value, unless prose follows.
            end = index + 1
            while end < len(blocks) and end - index <= 3 and not _level(blocks[end]) and len(_text(blocks[end])) <= 60 and _label(blocks[end]) not in META_LABELS and not _placeholder(blocks[end]):
                end += 1
            doomed.update(range(index, end))
        elif len(text) <= 80 and META_LINE.match(text):
            doomed.add(index)
        elif index < first_long and CARD_DATELINE.match(text):
            doomed.add(index)
        elif title_at < index < first_long and (DATE_LINE.match(text) or BARE_URL.match(text)):
            doomed.add(index)
        elif node.name == 'p' and _link_only(node) and MORE_LINK.match(text):
            doomed.add(index)
        elif index < first_long and node.name == 'p' and BULLET_TAGS.match(text) and all(len(part.split()) <= 4 for part in text.split('•') if part.strip()):
            doomed.add(index)
        elif node.name == 'ul' and re.match(r'^published\b', text, re.I) and re.search(r'\b(topics?|category|team)\b', text, re.I) and len(text) <= 400:
            doomed.add(index)
        elif index < first_long and (_short_link_list(node) or _nav_list(node)):
            doomed.add(index)
        elif len(text) <= 120 and text.endswith('Related Products'):
            # Product promos alternate an icon with a linked name, until the article starts.
            end = index + 1
            while end < len(blocks) and not _level(blocks[end]) and (_placeholder(blocks[end]) or len(_text(blocks[end])) <= 60 or _short_link_list(blocks[end]) or _empty(blocks[end])):
                end += 1
            doomed.update(range(index, end))
        elif len(text) <= 200 and node.name in {'p', 'div'} and INLINE_TAG_LINE.match(text):
            doomed.add(index)
        elif node.name == 'p' and text.casefold() == 'home' and _link_only(node) and index + 1 < len(blocks) and _text(blocks[index + 1]).startswith(CRUMB_SEPARATOR):
            # Breadcrumbs: each step can land in its own block once the layout is flattened.
            end = index + 1
            while end < len(blocks) and _text(blocks[end]).startswith(CRUMB_SEPARATOR) and len(_text(blocks[end])) <= 200:
                end += 1
            doomed.update(range(index, end))
        elif node.name == 'p' and index >= len(blocks) / 2 and len(text) <= 1500 and re.match(r'^disclaimer\s*:', text, re.I):
            doomed.add(index)
        elif len(text) <= 60 and set(text.casefold().split()) <= LANGUAGES:
            doomed.add(index)
        elif node.name == 'p' and _link_only(node) and SITE_LINK.match(text):
            doomed.add(index)
        elif node.name == 'p' and NEXT_ARTICLE.search(text) and _link_only(node) and len(text) <= 300:
            doomed.add(index)
        elif node.name == 'p' and text.endswith('View open roles') and len(text) <= 120:
            doomed.add(index)
        elif node.name == 'pre' and re.match(r'^@(misc|article|inproceedings|techreport)\s*\{', text):
            doomed.add(index)
            if index and _is_label(blocks[index - 1]) and re.search(r'\b(bibtex|cit(e|ation))\b', _text(blocks[index - 1]), re.I):
                doomed.add(index - 1)
        elif node.name == 'p' and _link_only(node) and CALL_TO_ACTION.match(text):
            # A promo reads heading, tagline, button.
            doomed.add(index)
            for back in (index - 1, index - 2):
                if back >= 0 and len(_text(blocks[back])) <= 100 and (getattr(blocks[back], 'name', None) in {'h5', 'h6'} or (back == index - 1 and not _link_only(blocks[back]))):
                    doomed.add(back)
        elif node.name == 'p' and AUTHOR_CARD_LINK.match(text):
            # The name and role stay as a credit; the link and blank photo go.
            doomed.add(index)
            if index + 1 < len(blocks) and _placeholder(blocks[index + 1]) and 'No description supplied' in _text(blocks[index + 1]):
                doomed.add(index + 1)
            for back in range(index - 1, max(index - 3, -1), -1):
                if getattr(blocks[back], 'name', None) == 'h1':
                    blocks[back].name = 'h4'
                    break


def _meta_list(node):
    labels = [_label(term) for term in node.find_all('dt')]
    return bool(labels) and all(label in META_LABELS for label in labels) and len(_text(node)) <= 600


def _mark_datelined_cards(blocks, doomed):
    """Teasers laid out as thumbnail, "December 2 16 min read", title, blurb; only in runs of two or more."""
    for index, node in enumerate(blocks):
        items = node.find_all('li', recursive=False) if getattr(node, 'name', None) in {'ul', 'ol'} else []
        if len(items) >= 2 and all(item.find(list(HEADINGS)) and any(CARD_DATELINE.match(_text(line)) for line in item.find_all('p')) for item in items):
            doomed.add(index)
    lines = [i for i, node in enumerate(blocks) if hasattr(node, 'get_text') and len(_text(node)) <= 60 and CARD_DATELINE.match(_text(node))]
    if len(lines) < 2:
        return
    for index in lines:
        doomed.add(index)
        if index and _placeholder(blocks[index - 1]):
            doomed.add(index - 1)
        if index + 1 < len(blocks) and _level(blocks[index + 1]):
            doomed.add(index + 1)
            after = index + 2
            if after < len(blocks) and getattr(blocks[after], 'name', None) == 'p' and len(_text(blocks[after])) <= 300:
                doomed.add(after)


def _mark_cards(blocks, doomed):
    """Runs of article teasers, with their thumbnails, wherever they fall."""
    for index, node in enumerate(blocks):
        if index in doomed or not hasattr(node, 'get_text') or not _card(node):
            continue
        neighbours = [blocks[i] for i in (index - 2, index + 2) if 0 <= i < len(blocks)]
        if any(_card(other) for other in neighbours) or (node.name in {'ul', 'ol'} and len(node.find_all('li', recursive=False)) >= 2):
            doomed.add(index)
            if index and _placeholder(blocks[index - 1]):
                doomed.add(index - 1)
            if index + 1 < len(blocks) and _placeholder(blocks[index + 1]):
                doomed.add(index + 1)


def _mark_after_back_to_top(blocks, doomed):
    """A "Go up" link closes the article; what follows is the site, unless it holds prose.

    Long pages may repeat the link after every section, so only the last one counts.
    """
    last = next((i for i in range(len(blocks) - 1, -1, -1) if _link_only(blocks[i]) and BACK_TO_TOP.match(_text(blocks[i]))), None)
    if last is None or any(len(_text(node)) >= LONG_PARAGRAPH for node in blocks[last + 1:]):
        return
    doomed.update(range(last, len(blocks)))
    # The arrow icon that sits on the link.
    if last and _placeholder(blocks[last - 1]) and 'No description supplied' in _text(blocks[last - 1]):
        doomed.add(last - 1)


def _mark_trailing(blocks, doomed):
    """Tag lists and stray links left dangling after the last real text."""
    index = len(blocks) - 1
    while index >= 0:
        node = blocks[index]
        cut_below = index + 1 in doomed or index + 1 == len(blocks)
        if index in doomed or _empty(node):
            doomed.add(index)
        elif getattr(node, 'name', None) in {'ul', 'ol'} and _short_link_list(node) and all(len(_text(item).split()) <= 4 for item in node.find_all('li', recursive=False)):
            doomed.add(index)
        elif _placeholder(node) and cut_below and ('No description supplied' in _text(node) or index + 1 < len(blocks)):
            doomed.add(index)
        elif getattr(node, 'name', None) == 'p' and _link_only(node) and len(_text(node).split()) <= 4 and not KEEP_LINK.match(_text(node)):
            doomed.add(index)
        elif _level(node) and (_level(node) >= 4 and len(_text(node)) <= 40 or SIGN_OFF.match(_text(node))) and cut_below:
            # A heading with nothing under it, such as an author card's name.
            doomed.add(index)
        else:
            break
        index -= 1


def _is_furniture_element(tag, all_chars):
    names = [*tag.get('class', []), tag.get('id') or '']
    if not any(FURNITURE_NAME.search(name) for name in names):
        return False
    if len(_text(tag)) > all_chars * MAX_FURNITURE_SHARE or tag.find(['h1', 'pre']):
        return False
    return not any(len(_text(block)) >= LONG_PARAGRAPH for block in tag.find_all(['p', 'li', 'blockquote', 'td', 'div']) if not block.find(['p', 'li', 'blockquote', 'td', 'div']))


def strip_named_furniture(root):
    """Remove blocks the page itself labels as furniture, while those labels still exist."""
    all_chars = len(_text(root))
    for tag in root.find_all(True):
        if not tag.decomposed and _is_furniture_element(tag, all_chars):
            tag.decompose()


def strip_boilerplate(soup):
    """Remove furniture in place and return the text removed, block by block."""
    root = soup
    while True:
        blocks = _blocks(root)
        if len(blocks) == 1 and getattr(blocks[0], 'name', None) in {'div', 'article', 'section', 'main'}:
            root = blocks[0]
        else:
            break
    tag_items = [item for item in root.find_all('li') if _is_tag_item(item)]
    # "By FORGE Lab, view all posts by this author": the names stay, the link text goes.
    for string in list(root.find_all(string=VIEW_ALL_POSTS)):
        string.replace_with(VIEW_ALL_POSTS.sub('', string))
    doomed = set()
    _mark_sections(blocks, doomed)
    _mark_lines(blocks, doomed)
    _mark_cards(blocks, doomed)
    _mark_datelined_cards(blocks, doomed)
    # After the other rules, so a promo already marked above the title doesn't protect what's left.
    _mark_above_title(blocks, doomed)
    _mark_after_back_to_top(blocks, doomed)
    # Second pass: tag lists can sit just above an author section that has now gone.
    _mark_trailing(blocks, doomed)
    # Footnotes keep their place; furniture just above them still goes.
    keep_from = next((i for i in range(len(blocks) - 1, -1, -1) if _label(blocks[i]) in KEEP_LABELS and i not in doomed), None)
    if keep_from is not None:
        index = keep_from - 1
        while index >= 0 and (index in doomed or _short_link_list(blocks[index]) or _empty(blocks[index])):
            doomed.add(index)
            index -= 1
    removed_chars = sum(len(_text(blocks[i])) for i in doomed)
    all_chars = sum(len(_text(node)) for node in blocks)
    if all_chars and removed_chars / all_chars > MAX_REMOVED:
        return []
    removed = []
    for item in tag_items:
        removed.append(_text(item))
        item.decompose()
    for index in sorted(doomed):
        node = blocks[index]
        if _text(node):
            removed.append(_text(node))
        if hasattr(node, 'decompose'):
            node.decompose()
        else:
            node.extract()
    return removed


def title_without_category(title, html):
    """Listing cards can run a category into the title; the article's own heading settles it."""
    if not html:
        return title
    heading = BeautifulSoup(html, 'html.parser').find('h1')
    plain = ' '.join((title or '').split())
    own = _text(heading) if heading else ''
    if len(own.split()) < 3 or plain == own or not plain.endswith(' ' + own):
        return title
    prefix = plain[:-len(own)].strip()
    # Punctuation means a deliberate title, like "Part 2: ..."; a category is just a word or few.
    if len(prefix.split()) > 4 or not prefix[0].isupper() or re.search(r'[^\w\s&-]', prefix):
        return title
    return own
