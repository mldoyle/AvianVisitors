"""Read the Nano worker's detections in the format the Avian Visitors sheets expect."""
from contextlib import closing
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import json
from urllib.parse import quote
from urllib.request import Request, urlopen


def bounded(params, name, default, maximum, minimum=1):
    return max(minimum, min(maximum, int(params.get(name, default))))


class VisitorViews:
    def __init__(self, db, events, params, profile):
        self.db = db
        self.events = events + """, local AS (
            SELECT *, datetime(heard,'unixepoch','localtime') AS stamp,
                   date(heard,'unixepoch','localtime') AS day,
                   CAST(strftime('%H',heard,'unixepoch','localtime') AS INTEGER) AS hour,
                   CAST(strftime('%M',heard,'unixepoch','localtime') AS INTEGER) AS minute
            FROM events
        ) """
        self.params = params
        now = datetime.now()
        requested = params.get('date', now.date().isoformat())
        day = date.fromisoformat(requested)
        if day.isoformat() != requested or day > now.date():
            raise ValueError("Invalid station date")
        self.anchor = now if day == now.date() else datetime.combine(day, time.max)
        self.day = day
        self.hours = bounded(params, 'hours', 24, 1_000_000)
        self.context = dict(date=day.isoformat(), station_date=now.date().isoformat(),
                            is_today=day == now.date(), anchor=self.anchor.isoformat(' ', 'seconds'),
                            as_of=now.astimezone().isoformat(timespec='seconds'))
        # Lifelist, the date index, and individual postcards always include station history.
        self.bounds = dict(profile=profile, since=0, now=now.timestamp())

    def rows(self, sql, **bindings):
        return [dict(row) for row in self.db.execute(self.events + sql, self.bounds | bindings)]

    def recent(self):
        start = 0 if self.hours == 1_000_000 else max(0, self.anchor.timestamp() - self.hours * 3600)
        rows = self.rows(""", ranked AS (
            SELECT *, count(*) OVER (PARTITION BY sci) AS n,
                   max(stamp) OVER (PARTITION BY sci) AS last_seen,
                   row_number() OVER (PARTITION BY sci ORDER BY score DESC, heard DESC, id DESC) AS rank
            FROM local)
            SELECT sci, com, n, score AS best_conf, last_seen, id || '.wav' AS top_file,
                   id AS detection_id, stamp AS top_at FROM ranked WHERE rank=1 ORDER BY last_seen DESC, sci""",
            since=start, now=self.anchor.timestamp())
        return dict(self.context, hours=self.hours, species=rows, site_name="Bird Alert",
                    reset_at_midnight=False, midnight_clamped=False,
                    window_start=datetime.fromtimestamp(start).isoformat(' ', 'seconds'))

    def species(self):
        sci = self.params['sci']
        limit = bounded(self.params, 'limit', 500, 1000)
        offset = bounded(self.params, 'offset', 0, 2**31-1, 0)
        focus = bounded(self.params, 'recording', 0, 2**63-1, 0)
        summary = self.rows("""SELECT com, count(*) AS total, min(stamp) AS first_seen,
            max(stamp) AS last_seen, max(score) AS best_conf FROM local WHERE sci=:sci""", sci=sci)[0]
        detections = self.rows("""SELECT id AS detection_id, day AS d, time(stamp) AS t,
            id || '.wav' AS file, score AS conf FROM local WHERE sci=:sci
            ORDER BY (id=:focus) DESC, heard DESC, id DESC LIMIT :limit OFFSET :offset""",
            sci=sci, focus=focus, limit=limit, offset=offset)
        return dict(sci=sci, summary=summary, detections=detections,
                    page=dict(limit=limit, offset=offset, returned=len(detections)))

    def lifelist(self):
        rows = self.rows("""SELECT sci, com, count(*) AS n, min(stamp) AS first_seen, max(stamp) AS last_seen,
            max(score) AS best_conf FROM local GROUP BY sci ORDER BY first_seen, sci""")
        return dict(species=rows, as_of=self.context['as_of'])

    def stats(self):
        end = self.anchor.timestamp()
        row = self.rows("""SELECT count(*) AS total, count(DISTINCT sci) AS species, min(day) AS started,
            count(CASE WHEN day=:day THEN 1 END) AS today, count(DISTINCT CASE WHEN day=:day THEN sci END) AS today_species,
            count(CASE WHEN heard>:hour_start THEN 1 END) AS last_hour,
            count(CASE WHEN heard>:week_start THEN 1 END) AS week,
            count(DISTINCT CASE WHEN heard>:week_start THEN sci END) AS week_species FROM local""",
            day=self.day.isoformat(), now=end, hour_start=end-3600, week_start=end-7*86400)[0]
        return dict(self.context, started=row['started'], totals=dict(detections=row['total'], species=row['species']),
                    today=dict(detections=row['today'], species=row['today_species']),
                    last_hour=dict(detections=row['last_hour']), week=dict(detections=row['week'], species=row['week_species']))

    def daily_counts(self, since=0):
        return self.rows("""SELECT day AS date, count(*) AS detections, count(DISTINCT sci) AS species
            FROM local GROUP BY day ORDER BY day""", since=since)

    def calendar(self):
        days = self.daily_counts()
        return dict(self.context, days=days, first_date=days[0]['date'] if days else None,
                    last_date=days[-1]['date'] if days else None)

    def timeseries(self):
        days = bounded(self.params, 'days', 30, 90)
        today = date.today()
        def midnight_ago(n):
            return datetime.combine(today-timedelta(days=n), time.min).timestamp()
        return dict(days=days, as_of=self.context['as_of'], daily=self.daily_counts(midnight_ago(days-1)),
                    by_hour=self.rows("""SELECT hour, count(*) AS detections FROM local
                        GROUP BY hour ORDER BY hour""", since=midnight_ago(30)))

    def firstseen(self):
        rows = self.rows("""SELECT sci, com, min(stamp) AS first_seen, count(*) AS total FROM local
            GROUP BY sci ORDER BY first_seen DESC, sci LIMIT :limit""", now=self.anchor.timestamp(),
            limit=bounded(self.params, 'limit', 10, 50))
        return dict(self.context, species=rows)

    def hourly(self):
        rows = self.rows("""SELECT sci, com, hour, count(*) AS n FROM local WHERE day=:day
            GROUP BY sci,hour ORDER BY hour""", day=self.day.isoformat(), now=self.anchor.timestamp(),
            since=datetime.combine(self.day, time.min).timestamp())
        birds = {}
        for row in rows:
            bird = birds.setdefault(row['sci'], dict(sci=row['sci'], com=row['com'], total=0, hours=[]))
            bird['total'] += row['n']
            bird['hours'].append(dict(hour=row['hour'], n=row['n']))
        ordered = sorted(birds.values(), key=lambda bird: (-bird['total'], bird['sci']))
        return dict(self.context, species=ordered[:bounded(self.params, 'limit', 15, 30)], anchor_hour=self.anchor.hour)

    def rhythm(self):
        days = bounded(self.params, 'days', 7, 30)
        end = self.anchor.timestamp()
        weekly = self.hours == 168
        start = end - 7*86400 if weekly else datetime.combine(self.day, time.min).timestamp()
        previous = start - 7*86400 if weekly else datetime.combine(self.day-timedelta(days=days), time.min).timestamp()
        def slots(lower, upper, divisor, key):
            rows = self.rows("""SELECT hour*60 + minute AS slot, round(count(*) * 1.0 / :divisor, 2) AS n
                FROM local WHERE heard < :upper GROUP BY slot ORDER BY slot""", since=lower, now=upper,
                upper=upper, divisor=divisor)
            return [dict(slot=row['slot'], **{key:row['n']}) for row in rows]
        slot = self.anchor.hour*60 + self.anchor.minute if self.context['is_today'] and not weekly else 1439
        mode = 'week' if weekly else 'all-day' if self.hours == 1_000_000 else 'day'
        return dict(self.context, days=days, hours=self.hours, slots=1440, mode=mode,
                    today=slots(start, end, 7 if weekly else 1, 'detections'),
                    avg=slots(previous, start, 7 if weekly else days, 'avg'), now_slot=slot, now_hour=slot//60,
                    range_start_slot=max(0, slot-self.hours*60+1) if self.hours <= 12 else 0,
                    range_end_slot=slot if self.hours <= 12 else 1439)


ACTIONS = {name: getattr(VisitorViews, name) for name in
           ('recent', 'species', 'lifelist', 'stats', 'calendar', 'timeseries', 'firstseen', 'hourly', 'rhythm')}


def visitor_data(station, events, params):
    action = ACTIONS[params.get('action', 'stats')]
    with closing(station.connect()) as db:
        db.execute('BEGIN')
        return action(VisitorViews(db, events, params, station.worker.PROFILE))


@lru_cache(maxsize=512)
def species_description(sci):
    # The public reference lookup only receives the species name.
    url = 'https://en.wikipedia.org/api/rest_v1/page/summary/' + quote(sci.replace(' ', '_'), safe='')
    request = Request(url, headers={'User-Agent': 'BirdAlert/1.0 (https://github.com/mldoyle/AvianVisitors)'})
    with urlopen(request, timeout=4) as response:
        entry = json.load(response)
    return dict(extract=entry.get('extract', ''), source=dict(url=entry['content_urls']['desktop']['page']))
