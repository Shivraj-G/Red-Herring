import json

from pipeline.crawl.sample_segments import format_line, load, main, sample, summarize


def rec(domain, text, tag="p", btn=False, modal=False, kind="landing"):
    return {"domain": domain, "text": text, "page_kind": kind,
            "context": {"tag": tag, "in_button_or_link": btn, "in_modal": modal}}


DATA = [rec("a.com", f"a text {i}") for i in range(30)] + [rec("b.com", f"b text {i}") for i in range(3)]


def write(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records) + "\n", encoding="utf-8")


def test_load_skips_blank_lines(tmp_path):
    write(tmp_path / "s.jsonl", DATA)
    assert len(load(tmp_path / "s.jsonl")) == 33


def test_sample_is_seeded_and_capped():
    assert sample(DATA, 10, seed=1) == sample(DATA, 10, seed=1)
    assert sample(DATA, 10, seed=1) != sample(DATA, 10, seed=2)
    assert len(sample(DATA, 1000)) == len(DATA)


def test_per_domain_sampling_gives_small_domains_a_voice():
    picked = sample(DATA, 100, per_domain=5)
    domains = [r["domain"] for r in picked]
    assert domains.count("a.com") == 5 and domains.count("b.com") == 3


def test_summary_counts():
    data = [rec("a.com", "hello there", btn=True), rec("a.com", "x" * 10, modal=True), rec("b.com", "y" * 20)]
    s = summarize(data)
    assert s["segments"] == 3 and s["domains"] == {"a.com": 2, "b.com": 1}
    assert s["in_button_or_link"] == 1 and s["in_modal"] == 1


def test_format_line_marks_flags_and_truncates():
    line = format_line(rec("a.com", "z" * 500, tag="button", btn=True), width=50)
    assert "B-" in line and line.endswith("…") and len(line.split("| ")[1]) == 50


def test_main_prints_summary_and_sample(tmp_path, capsys):
    write(tmp_path / "s.jsonl", DATA)
    assert main(["--path", str(tmp_path / "s.jsonl"), "--n", "5"]) == 0
    out = capsys.readouterr().out
    assert "33 segments from 2 domains" in out and out.count(" | ") >= 5


def test_main_reports_a_missing_file(tmp_path, capsys):
    assert main(["--path", str(tmp_path / "nope.jsonl")]) == 2
    assert "not found" in capsys.readouterr().err


def test_main_reports_an_empty_file(tmp_path, capsys):
    (tmp_path / "s.jsonl").write_text("", encoding="utf-8")
    assert main(["--path", str(tmp_path / "s.jsonl")]) == 2


def test_match_keeps_only_matching_segments_case_insensitively(tmp_path, capsys):
    data = [rec("a.com", "HURRY! Offer ends soon"), rec("a.com", "Plain nav link"), rec("b.com", "Only 3 left")]
    write(tmp_path / "s.jsonl", data)
    assert main(["--path", str(tmp_path / "s.jsonl"), "--match", "hurry|only \\d+ left"]) == 0
    out = capsys.readouterr().out
    assert "2 of 3 segments match" in out
    assert "HURRY" in out and "Only 3 left" in out and "Plain nav link" not in out


def test_match_with_no_hits_says_so(tmp_path, capsys):
    write(tmp_path / "s.jsonl", DATA)
    assert main(["--path", str(tmp_path / "s.jsonl"), "--match", "zzzz"]) == 0
    assert "0 of 33 segments match" in capsys.readouterr().out


def test_bad_regex_is_reported_not_a_crash(tmp_path, capsys):
    write(tmp_path / "s.jsonl", DATA)
    assert main(["--path", str(tmp_path / "s.jsonl"), "--match", "(unclosed"]) == 2
    assert "Bad --match regex" in capsys.readouterr().err
