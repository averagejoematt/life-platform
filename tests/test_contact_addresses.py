"""No plain address at the owner's domains in the tracked tree or in build output (scripts/check_contact_addresses.py),
and the privacy policy keeps a working contact route without one."""

import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import check_contact_addresses as cca  # noqa: E402

AT = chr(64)
PLAIN = AT.join(["someone", "averagejoematt.com"])


def _read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def test_the_tracked_tree_is_clean():
    issues, read = cca.scan_files(cca.tracked_files())
    assert read > 1000
    assert not issues, "\n".join(issues)


@pytest.mark.parametrize("at", ["@", "%40", "&#64;", "&#x40;", "&commat;", "\\u0040", " [at] ", "(at)"])
@pytest.mark.parametrize("domain", [*cca.DOMAINS, "aws." + cca.PERSONAL])
def test_a_planted_address_is_found_in_every_encoding(at, domain):
    assert cca.find(f"\nwrite to Some.One+x{at}{domain}.") == [("some.one+x", domain, 2)]


@pytest.mark.parametrize(
    "text",
    [
        "https://averagejoematt.com/privacy/",
        "https://bsky.app/profile/averagejoematt.bsky.social and https://www.youtube.com/@averagejoematt",
        AT.join(["someone", "averagejoematt.community"]),
        AT.join(["someone", "example.invalid"]),
        '["someone", "averagejoematt", "com"]',
    ],
)
def test_links_handles_and_other_domains_are_not_findings(text):
    assert cca.find(text) == []


def test_the_allowlist_is_exact_in_both_directions(tmp_path):
    (tmp_path / "a.md").write_text(f"{PLAIN}\n{PLAIN}\n")
    row = ("a.md", "someone", cca.SITE)
    scan = lambda n: cca.scan_files(["a.md"], root=str(tmp_path), allowed=((*row, n, "why"),))[0]  # noqa: E731
    assert scan(2) == []
    assert "allowed 1" in scan(1)[0]
    assert "stale" in scan(3)[0]
    assert PLAIN not in scan(1)[0]  # a CI log is public


def test_every_allowlist_row_is_dated_and_reasoned():
    for path, _local, _domain, count, why in cca.ALLOWED:
        assert count > 0 and re.match(r"\d{4}-\d{2}-\d{2}: .{20,}", why), path


def test_build_output_has_no_allowlist_and_an_empty_build_is_not_a_pass(tmp_path):
    assert cca.dist_issues(str(tmp_path))
    (tmp_path / "index.html").write_text("<p>hello</p>")
    assert cca.dist_issues(str(tmp_path)) == []
    (tmp_path / "app.js").write_text(f'x="mailto:{PLAIN}"')
    assert len(cca.dist_issues(str(tmp_path))) == 1


def test_the_check_is_wired_to_the_build_and_to_a_required_job():
    assert "check_contact_addresses.dist_issues(dist)" in _read("scripts/check_www_build.py")
    assert "run: python3 scripts/check_contact_addresses.py" in _read(".github/workflows/secret-scan.yml")


def test_the_policy_keeps_its_contact_route():
    assert _read("www/src/privacy/policy.json").count("data-contact-reveal") == 4
    assert 'import "../../../islands/contact.js"' in _read("www/src/pages/privacy/policy/index.astro")
    assert 'src="/assets/js/contact_reveal.js"' in _read("site/privacy/index.html")
    code = [_read(p).split("const MAILBOX", 1)[1] for p in ("www/src/islands/contact.js", "site/assets/js/contact_reveal.js")]
    assert code[0] == code[1]
