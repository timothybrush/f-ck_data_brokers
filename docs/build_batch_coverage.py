"""Regenerate the public coverage table and source ledger using only shipped project data."""

import csv
import io
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
from fuck_data_brokers import batch, coverage, laws, regions  # noqa: E402


def sources():
    """Show the local registration ID, including secondary registrations, alongside the delivery key."""
    raw, usable, excluded = coverage.catalog()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(['Broker', 'Key', 'Method', 'Markets', 'Registration', 'Evidence', 'Scope'])
    covered, sellers = set(), {}

    def line(key, row, markets, url, number='', note=''):
        method = 'Control' if row.get('mode') == 'manual' else 'Email' if row['email'] else 'Form'
        if regions.sells_work(row):
            note += '. Sells work contacts, so not in the batch'
            sellers[key] = row['name'].strip()
        else:
            covered.add(key)
        writer.writerow([row['name'], key, method, markets, number, url, note.replace('..', '.')])

    for code in coverage.REGISTRIES:
        for key, page, number in coverage.registrations(code, raw, usable, excluded):
            if key in coverage.reviewed(code):
                line(key, usable[key], code, page, number, 'State registration')
    for key, entry in coverage.markets()['providers'].items():
        for proof in entry['sources']:
            for code in proof['markets']:
                if key not in coverage.reviewed(code):
                    raise ValueError('Missing reviewed route for ' + key + ' in ' + code)
            line(key, usable[key], ' '.join(proof['markets']), proof['url'], note=proof.get('note', 'Reviewed provider listing'))
    outside = len(covered)
    for place, code in regions.PLACES.items():
        for key, row in regions.reviewed(place).items():
            line(key, row, code.upper(), row['evidence'], note=row['category'])
    withheld = {key: b['name'].strip() for key, b in usable.items()
                if key not in covered and key not in sellers and not key.startswith(('tel-', 'app-'))}
    if set(withheld) != set(coverage.markets()['withheld']):
        raise ValueError('Update the market review for excluded brokers.')
    return out.getvalue(), outside, len(covered), withheld, sellers


def counts(rows):
    rows = batch.without_sellers(rows)
    letters = sum(bool(b['email']) for b in rows.values())
    controls = sum(b.get('mode') == 'manual' for b in rows.values())
    return str(letters) + ' | ' + str(len(rows) - letters - controls) + ' | ' + str(controls)


def summary(outside, total, withheld, sellers):
    body = """# Which brokers can I contact together?

Run `python fuck_data_brokers.py optout-all --preview` to see eligible names, email destinations and sources for your location. Omit `--preview` to approve one batch. Use the [broker source table](batch-sources.csv) to look up a specific provider or registration. The [second review of 24 brokers](market-review.md) explains the new routes and their limits.

**Coverage describes a market.** It does not establish that a company knows you, that a particular county is covered or that a deletion will succeed. The figures below are upper bounds before skips, pending requests and past results. Distinct companies sometimes share a privacy inbox. The table counts each company separately even then.

## How a broker qualifies

* The [California](https://cppa.ca.gov/data_broker_registry/), [Oregon](https://dfr.oregon.gov/business/licensing/data-broker-registry/Pages/index.aspx) and [Texas](https://texas-sos.appianportalsgov.com/data-broker-registry) lists establish a state-specific route. The bundled California file dated 30 October 2026 was checked against the public CSV on 21 December 2026. The Oregon and Texas imports date from 26 and 19 November 2026 respectively. A registration is evidence for that state only. A second registration can add a second state to the same broker.
* The [published market list](../src/fuck_data_brokers/data/batch_markets.json) links providers to particular countries, territories or states using local directories, product coverage or reviewed provider information. For example, [Lusha](https://www.lusha.com/data/) and [MoltSets](https://moltsets.com/our-data/global-coverage/) publish contact or profile counts. Some local listings come from the project's [previously reviewed reports](../src/fuck_data_brokers/data/more_brokers.json). Pages and registrations can change. Some pages could not be reopened during this update. The batch uses the shipped evidence and does not query a broker about you.
* [Mainland China, Hong Kong, Macao and Taiwan](regional-coverage.md) retain their own source and destination checks. Account platforms, phone carriers, custom addresses, excluded entries and unverified markets stay out of the batch.
* Missing geographic restrictions never qualify a broker. An EEA-wide preview without a country requires evidence across all 30 countries. The US-wide list requires nationwide coverage. Choosing a state or country adds local entries. **Anywhere else** requires a recognised country or territory. It never means every broker.
* The source table uses two-letter market codes, plus `US-XX` for a US state or DC and `CA-QC` for Quebec. `CA` means Canada. US nationwide entries apply to states. DC needs its own listing. Market codes, registration IDs and provider names can repeat when the evidence differs.

"""
    body += ('The review includes **' + str(total) + ' distinct service records** across all locations, including ' +
             str(outside) + ' available outside the original four markets. A provider can have several routes. '
             'The counts below overlap and should not be added together.\n\n')
    body += '## Setup locations\n\n| Location | Emails | Forms | Browser or phone |\n| --- | ---: | ---: | ---: |\n'
    for place, (name, _) in laws.PLACES.items():
        if place == 'other':
            body += '| Anywhere else | Depends on country | Depends on country | 0 |\n'
            continue
        if place in regions.PLACES:
            rows = regions.reviewed(place)
        else:
            rows = coverage.reviewed(coverage.market({'place': place}))
        if place in ('us_other', 'eu'):
            name += ' (without further detail)'
        body += '| ' + name + ' | ' + counts(rows) + ' |\n'
    body += '\n## Other US states and DC\n\nUse a full state name or a code such as `US-OH`.\n\n'
    body += '| Location | Emails | Forms | Browser or phone |\n| --- | ---: | ---: | ---: |\n'
    for code, name in coverage.STATES.items():
        if name not in laws.US_PLACES:
            body += '| ' + coverage.label('US-' + code) + ' | ' + counts(coverage.reviewed('US-' + code)) + ' |\n'
    body += '\n## EEA countries\n\n| Country | Emails | Forms | Browser or phone |\n| --- | ---: | ---: | ---: |\n'
    for code in sorted(coverage.EEA, key=coverage.label):
        body += '| ' + coverage.label(code) + ' | ' + counts(coverage.reviewed(code)) + ' |\n'
    body += '\n## Still outside the batch\n\nThese records are excluded until both coverage and a request route are established.\n\n'
    for key, name in sorted(withheld.items(), key=lambda pair: pair[1].casefold()):
        body += '* **' + name + '** — ' + coverage.markets()['withheld'][key] + '\n'
    body += ('\n## Sellers of work contacts\n\nThe batch leaves these out unless you choose otherwise. Run `optout-all --everyone` to include those your location allows, '
             'or choose one by its full name. A few also hold a California, Oregon or Texas registration and stay in that state\'s batch.\n\n')
    for name in sorted(set(sellers.values()), key=str.casefold):
        body += '* ' + name + '\n'
    return body + '\nTo update the table after reviewing sources, run `python docs/build_batch_coverage.py`. Use `--check` to compare without writing.\n'


if __name__ == '__main__':
    table, outside, total, withheld, sellers = sources()
    for name, text in [('batch-sources.csv', table), ('batch-coverage.md', summary(outside, total, withheld, sellers))]:
        target = HERE / name
        if '--check' in sys.argv:
            if target.read_text(encoding='utf-8') != text:
                raise SystemExit('Out of date: ' + name)
        else:
            target.write_bytes(text.encode('utf-8'))
    print(total, 'service records,', outside, 'outside the original four markets,', len(withheld), 'withheld.')
