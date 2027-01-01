import random
from collections import Counter
from datetime import date, timedelta

import pytest

from app import db
from app.routes import pick
from conftest import add, new_collection, rows


def change(sql, *values):
    connection = db.connect()
    connection.execute(sql, values)
    connection.commit()
    connection.close()


@pytest.fixture
def chances(monkeypatch):
    """Records the chance each item was given, as {item: chance}, most recent draw last."""
    seen, real = [], random.choices

    def choices(ids, weights):
        seen.append(dict(zip(ids, weights)))
        return real(ids, weights)
    monkeypatch.setattr(pick.random, "choices", choices)
    return seen


def test_recent_picks_come_up_less_often(ann, chances):
    collection, _ = new_collection(ann, "2-records")
    new, today, halfway, ages = (add(ann, collection, title=t) for t in ("New", "Today", "Halfway", "Ages ago"))
    for item, days in ((today, 0), (halfway, 15), (ages, 400)):
        ann.post(f"/items/{item}/pick")
        change("UPDATE activity SET created_at = datetime('now', ?) WHERE item_id = ?", f"-{days} days", item)
    ann.get(f"/collections/{collection}/pick")
    assert chances[-1] == pytest.approx({new: 1, today: .1, halfway: .5, ages: 1}, abs=.01)

    ann.post(f"/items/{ages}/pick")                      # the latest time is the one that counts
    ann.get(f"/collections/{collection}/pick?skip={new}")
    assert chances[-1] == pytest.approx({today: .1, halfway: .5, ages: .1}, abs=.01)
    ann.post(f"/activity/{rows('SELECT max(id) AS id FROM activity')[0]['id']}/undo")
    ann.get(f"/collections/{collection}/pick")
    assert chances[-1][ages] == 1

    random.seed(1)
    drawn = Counter(ann.get(f"/collections/{collection}/pick").json()["pick"]["id"] for _ in range(400))
    assert 0 < drawn[today] < 40 and drawn[new] > 100    # rarely, but not never


def test_one_thing_is_still_picked(ann):
    collection, _ = new_collection(ann, "2-records")
    item = add(ann, collection, title="Only")
    ann.post(f"/items/{item}/pick")
    assert ann.get(f"/collections/{collection}/pick?skip={item}").json()["pick"]["id"] == item


def test_pens_and_inks_use_their_history(ann, chances):
    pens, _ = new_collection(ann, "3-pens")
    inks, _ = new_collection(ann, "4-inks")
    ago = lambda days: (date.today() - timedelta(days=days)).isoformat()
    heron, rook, full = (add(ann, pens, title=t) for t in ("Heron", "Rook", "Full"))
    dusk, moss, plum = (add(ann, inks, title=t) for t in ("Dusk", "Moss", "Plum"))
    ann.post(f"/items/{heron}/ink", data={"ink": dusk, "day": ago(40)})
    ann.post("/links/1/clean", data={"day": ago(15)})
    ann.post(f"/items/{full}/ink", data={"ink": moss, "day": ago(90)})      # still in there, so it's in use today
    ann.get(f"/collections/{pens}/pick")
    assert chances[-2] == pytest.approx({heron: .5, rook: 1}, abs=.06)   # the app counts days from midnight here, but "now" is in UTC
    assert chances[-1] == pytest.approx({dusk: .5, moss: .1, plum: 1}, abs=.06)
