from pathlib import Path

import pytest

from intel_sourcerer.pir import compile_term, evaluate, load_pirs, main, match_article, parse_pirs

ROOT = Path(__file__).resolve().parents[1]


def pirs(**overrides):
    entry = {
        "id": "PIR-1",
        "question": "Who is ransoming banks?",
        "priority": 1,
        "require": {"threat": ["ransom*", "extortion"], "sector": ["bank*", "credit union"]},
        "boost": ["canada"],
        "exclude": ["webinar"],
    }
    entry.update(overrides)
    return parse_pirs({"pir": [entry]})


def test_whole_word_terms_skip_partial_words_but_allow_plurals():
    term = compile_term("bank")
    assert term.pattern.search("Two banks hit")
    assert not term.pattern.search("River embankment")
    assert not term.pattern.search("Bankrupt vendor")


def test_prefix_and_phrase_terms():
    assert compile_term("ransom*").pattern.search("New RANSOMWARE strain").group(0) == "RANSOMWARE"
    assert compile_term("credit union").pattern.search("A credit\n union in Ohio")
    with pytest.raises(ValueError):
        compile_term("ran*som")


def test_every_required_group_must_match():
    [pir] = pirs()
    assert evaluate(pir, "Akira ransomware hits regional bank").matched
    result = evaluate(pir, "Akira ransomware hits hospital")
    assert not result.matched
    assert result.missing == ("sector",)


def test_summary_counts_but_scores_below_title():
    [pir] = pirs()
    in_title = evaluate(pir, "Ransomware gang targets banks")
    in_summary = evaluate(pir, "Ransomware gang expands", "<p>Victims include two <b>banks</b>.</p>")
    assert in_summary.matched
    assert in_summary.hits["sector"].field == "summary"
    assert in_title.score > in_summary.score
    assert "sector=banks (summary)" in in_summary.reason()


def test_boost_raises_score_and_exclude_vetoes_title():
    [pir] = pirs()
    plain = evaluate(pir, "Ransomware hits bank")
    boosted = evaluate(pir, "Ransomware hits Canadian bank in Canada")
    assert boosted.score == plain.score + 1
    vetoed = evaluate(pir, "Webinar: ransomware and your bank")
    assert not vetoed.matched and vetoed.excluded_by.found == "Webinar"


def test_match_article_orders_by_priority_and_skips_disabled():
    data = {"pir": [
        {"id": "LOW", "question": "q", "priority": 3, "require": {"t": ["ransom*"]}},
        {"id": "HIGH", "question": "q", "priority": 1, "require": {"t": ["bank*"]}},
        {"id": "OFF", "question": "q", "priority": 1, "enabled": False, "require": {"t": ["bank*"]}},
    ]}
    assert [r.pir.id for r in match_article(parse_pirs(data), "Ransomware at a bank")] == ["HIGH", "LOW"]


@pytest.mark.parametrize("bad", [
    {"require": {}},
    {"require": {"threat": []}},
    {"priority": 9},
    {"question": " "},
])
def test_invalid_pirs_are_rejected(bad):
    with pytest.raises(ValueError):
        pirs(**bad)


def test_duplicate_ids_are_rejected():
    entry = {"id": "PIR-1", "question": "q", "require": {"t": ["x1"]}}
    with pytest.raises(ValueError, match="unique id"):
        parse_pirs({"pir": [entry, entry]})


def test_shipped_config_loads():
    loaded = load_pirs(ROOT / "config" / "pir.toml")
    assert loaded and all(pir.require for pir in loaded)


def test_cli_title_mode(capsys, tmp_path):
    config = tmp_path / "pir.toml"
    config.write_text('[[pir]]\nid = "PIR-1"\nquestion = "q"\nboost = ["canadian"]\n'
                      '[pir.require]\nthreat = ["ransom*"]\nsector = ["credit union"]\n')
    assert main(["--config", str(config), "--title", "Akira ransomware hits Canadian credit union"]) == 0
    assert "MATCH   PIR-1: threat=ransomware · sector=credit union · boost: canadian" in capsys.readouterr().out


def test_regex_terms_match_name_families():
    term = compile_term(r"re:(?:apt|ta)\d{2,4}")
    assert term.pattern.search("TA584 innovates initial access").group(0) == "TA584"
    assert not term.pattern.search("Aptitude tests")
    with pytest.raises(ValueError, match="regex"):
        compile_term("re:(unclosed")


def test_one_word_cannot_satisfy_two_groups():
    data = {"pir": [{"id": "P", "question": "q", "require": {"a": ["exploit*"], "b": ["exploit*", "persistence"]}}]}
    [pir] = parse_pirs(data)
    assert evaluate(pir, "Exploits explained").missing == ("b",)
    assert evaluate(pir, "Exploits and persistence").matched


def test_title_only_ignores_summary():
    [pir] = pirs(title_only=True)
    assert not evaluate(pir, "Ransomware gang expands", "Victims include two banks.").matched
    assert evaluate(pir, "Ransomware gang hits banks", "").matched


def test_library_rows_show_pir_chips_and_detail(tmp_path, monkeypatch):
    from intel_sourcerer.library import render_library_rows

    config = tmp_path / "pir.toml"
    config.write_text('[[pir]]\nid = "PIR-9"\nquestion = "Who hits <banks>?"\npriority = 1\n'
                      '[pir.require]\nthreat = ["ransom*"]\nsector = ["bank*"]\n')
    monkeypatch.setenv("INTEL_PIR_CONFIG", str(config))
    row = {
        "url": "https://example.com/a", "source_id": "s", "title": "Ransomware hits banks", "published_at": "2026-11-01T00:00:00+00:00",
        "author": None, "content_text": "", "preview_text": "", "summary_html": "", "content_status": "full_text",
        "discovered_at": "2026-11-01", "content_format": "article", "media_json": "[]", "word_count": 100, "is_read": 0,
        "notes": "", "notes_format": "html", "notes_updated_at": None, "notes_revision": 0, "triage": None,
        "content_html": "", "content_markdown": "", "has_transcript": 0, "publisher": "Pub", "source_type": "security_vendor",
        "highlights_json": "[]", "tags_json": "[]", "topics_json": "[]", "position_fraction": None, "position_updated_at": None,
    }
    html = render_library_rows([row], selected=row["url"])
    assert '<span class="lib-pir lib-pir-p1"' in html
    assert "threat=ransomware · sector=banks" in html
    assert "Who hits &lt;banks&gt;?" in html and "<banks>" not in html


def test_missing_or_broken_pir_config_means_no_pirs(tmp_path, monkeypatch):
    from intel_sourcerer.pir import active_pirs

    monkeypatch.setenv("INTEL_PIR_CONFIG", str(tmp_path / "absent.toml"))
    assert active_pirs() == []
    broken = tmp_path / "broken.toml"
    broken.write_text("[[pir]]\nid = 'x'\n")
    monkeypatch.setenv("INTEL_PIR_CONFIG", str(broken))
    assert active_pirs() == []


def _row(url, title):
    return {
        "url": url, "source_id": "s", "title": title, "published_at": "2026-11-01T00:00:00+00:00",
        "author": None, "content_text": "", "preview_text": "", "summary_html": "", "content_status": "full_text",
        "discovered_at": "2026-11-01", "content_format": "article", "media_json": "[]", "word_count": 100, "is_read": 0,
        "notes": "", "notes_format": "html", "notes_updated_at": None, "notes_revision": 0, "triage": None,
        "content_html": "", "content_markdown": "", "has_transcript": 0, "publisher": "Pub", "source_type": "security_vendor",
        "highlights_json": "[]", "tags_json": "[]", "topics_json": "[]", "position_fraction": None, "position_updated_at": None,
    }


def test_library_filters_by_pir(tmp_path, monkeypatch):
    from intel_sourcerer.library import render_library_rows

    config = tmp_path / "pir.toml"
    config.write_text('[[pir]]\nid = "A"\nname = "Ransom"\nquestion = "q"\n[pir.require]\nt = ["ransom*"]\n'
                      '[[pir]]\nid = "B"\nquestion = "q"\n[pir.require]\nt = ["phishing"]\n')
    monkeypatch.setenv("INTEL_PIR_CONFIG", str(config))
    rows = [_row("https://e.com/1", "Ransomware wave"), _row("https://e.com/2", "Phishing kit"), _row("https://e.com/3", "Quarterly earnings")]

    def titles(html):
        return [t for t in ("Ransomware wave", "Phishing kit", "Quarterly earnings") if f"<h2>{t}</h2>" in html]

    assert titles(render_library_rows(rows, pir="A")) == ["Ransomware wave"]
    assert titles(render_library_rows(rows, pir="any")) == ["Ransomware wave", "Phishing kit"]
    unfiltered = render_library_rows(rows, pir="nope")
    assert len(titles(unfiltered)) == 3
    assert "A · Ransom <span>1</span>" in unfiltered and "Any PIR <span>2</span>" in unfiltered
    filtered = render_library_rows(rows, pir="A")
    assert 'class="lib-active-chip">PIR: A · Ransom' in filtered
    assert "pir=A" in filtered  # links and pages keep the filter


def _without_needles(pirs):
    from dataclasses import replace

    strip = lambda terms: tuple(replace(t, needle=None) for t in terms)
    return [replace(p, require={g: strip(t) for g, t in p.require.items()}, boost=strip(p.boost), exclude=strip(p.exclude)) for p in pirs]


def test_substring_check_and_cache_give_identical_results():
    import intel_sourcerer.pir as pir_module

    loaded = load_pirs(ROOT / "config" / "pir.toml")
    summary = "Threat actors used credential theft against a bank. KEV entry added."
    titles = ["What defenders need to know about ARTEX, the agentic AI framework threat actors abuse",
              "Introducing Gemini 4 Neon", "Quarterly earnings call", "CVE-2026-1234 exploited in the wild",
              "TA584 Innovates Initial Access", "RANSOMWARE hits Credit\nUnion"]
    first = [[r.reason() for r in match_article(loaded, t, summary)] for t in titles]
    again = [[r.reason() for r in match_article(loaded, t, summary)] for t in titles]
    pir_module._MATCH_CACHE.clear()
    reference = [[r.reason() for r in match_article(_without_needles(loaded), t, summary)] for t in titles]
    assert first == again == reference
    assert any(first)  # the titles above do exercise matches
