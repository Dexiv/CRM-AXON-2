"""Standalone, offline calendar invariant check over one Gregorian cycle."""
from datetime import date, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from axon.core.calendar_shift import PERIOD, project


def run():
    fields = [{"id":"until","type":"date","boundary":"end"},
              {"id":"from_day","type":"date","boundary":"start"}]
    first, last = date(2000,1,1), date(2400,1,1)
    count = (last-first).days
    for index in range(count):
        start = first + timedelta(days=index)
        duration = index % 100 + 1
        end = start + timedelta(days=duration)
        original = {"from_day":start.isoformat(), "until":end.isoformat()}
        for shift, reverse, offset in (("+1D","-1D",1),("-1W","+1W",-7)):
            outcome = project(PERIOD,shift,fields,original)
            a,b = (date.fromisoformat(outcome[k]).toordinal() for k in ("from_day","until"))
            if (a != start.toordinal()+offset or b-a != duration or
                    project(PERIOD,reverse,fields,outcome) != original):
                raise AssertionError((index,shift))
    print("Calendar cycle OK:",count,"start dates,",count*2,"round trips")


if __name__ == "__main__":
    run()
