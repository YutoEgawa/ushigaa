"""Reviewed speaker identities. Never infer a namesake from the host chamber alone."""
import re
from functools import lru_cache
from pathlib import Path

HOUSES = {"shugiin": "衆議院", "sangiin": "参議院"}


@lru_cache
def reviewed():
    rows = {}
    path = Path(__file__).resolve().parents[1] / "data" / "kokkai_oniki_review.tsv"
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        issue, host, group, house, orders = line.split("\t")
        for order in orders.split(","):
            key = issue + "_" + order
            if key in rows:
                raise ValueError("Duplicate review ID")
            rows[key] = (host, group, HOUSES[house])
    return rows


class ReviewRequired(ValueError):
    pass


def identify(name, host, issue, speech, *, namesake):
    """Return the represented house, or stop for review before writes."""
    text = re.sub(r"\s+", "", speech.get("speech") or "")
    title = re.match(r"^○?(衆議院|参議院)議員[（(]", text)
    explicit = title[1] if title else None
    if name != "鬼木誠" and not namesake:
        return host
    sid = str(speech.get("speechID") or "")
    group = (speech.get("speakerGroup") or "").strip()
    if name == "鬼木誠":
        decision = reviewed().get(sid)
        if decision:
            chamber, affiliation, owner = decision
            if (not sid.startswith(issue + "_") or host != chamber or group != affiliation
                    or (explicit and explicit != owner) or (owner != host and explicit != owner)):
                raise ReviewRequired("reviewed metadata changed")
            # The 2023-03-09 conflict is resolved by the committee's official roster.
            if owner == "衆議院" and "立憲民主・社民の鬼木誠" in text[:100]:
                raise ReviewRequired("conflicting introduction")
            return owner
        # Unreviewed appearances require independent agreement. Never treat
        # a caucus recorded on its own as proof of identity.
        introduced = None
        if re.search(r"立憲民主(?:・社民)?(?:・無所属)?の鬼木誠", text[:100]):
            introduced = "参議院"
        elif re.search(r"自由民主党(?:・無所属の会)?の鬼木誠", text[:100]):
            introduced = "衆議院"
        expected = {"自由民主党・無所属の会": "衆議院", "立憲民主・社民": "参議院",
                    "立憲民主・社民・無所属": "参議院", "立憲民主・無所属": "参議院"}.get(group)
        evidence = {v for v in (explicit, introduced) if v}
        if expected and evidence <= {expected} and (explicit == expected or host == expected):
            return expected
    raise ReviewRequired("ambiguous speaker")


def public_id(speech):
    sid = str(speech.get("speechID") or "")
    return sid if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid) else "invalid-id"
