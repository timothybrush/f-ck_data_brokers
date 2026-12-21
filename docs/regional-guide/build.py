"""Build the portable wiki download from the same templates and coverage as the CLI."""

import argparse
import json
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'src'))

from fuck_data_brokers import optouts, regions


def guide():
    data = json.loads((HERE / 'guide.json').read_text(encoding='utf-8'))
    # Each route, including its evidence, must come from the selected place.
    data['providers'] = {}
    data['commands'] = {}
    for place, code in regions.PLACES.items():
        providers = []
        for key, row in regions.reviewed(place).items():
            route = code + '-' + key
            data['commands'][route] = regions.action(row)
            data['links'][route] = row['rights_url']
            data['links'][route + '-coverage'] = row['evidence']
            if row['contact_source'] != row['rights_url']:
                data['links'][route + '-instructions'] = row['contact_source']
            title = row['name'] + (' · ' + row['alias'] if row.get('alias') else '')
            providers.append([route, title, row['category'], row['instructions']])
        data['providers'][code] = providers
    data['texts'] = {}
    for code, languages in optouts.REQUESTS.items():
        kinds = ['marketing', 'removal', 'profile', 'followup', 'verify']
        if code == 'cn':
            kinds.extend(optouts.SPECIFIC)
        data['texts'][code] = {
            lang: {kind: optouts.template(code, lang, kind) for kind in kinds}
            for lang in languages
        }
    return data


def build(folder):
    data = guide()
    source = (HERE / 'index.html.in').read_text(encoding='utf-8')
    encoded = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    page = source.replace('@@DATA@@', encoded)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'regional-opt-outs.html').write_bytes(page.encode())
    path = folder / 'regional-opt-outs.zip'
    with ZipFile(path, 'w') as archive:
        def put(name, text):
            # Keep machine paths and local timestamps out of the public archive.
            archive.writestr(ZipInfo(name), text.encode(), compress_type=ZIP_DEFLATED)

        put('Start here.html', page)
        put('Guide.md', (HERE.parent / 'regional-opt-outs.md').read_text(encoding='utf-8'))
        for code, languages in data['texts'].items():
            for lang, requests in languages.items():
                for kind, (subject, body) in requests.items():
                    put(f'templates/{code}/{lang}/{kind}.txt', subject + '\n\n' + body + '\n')
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='destination for the standalone HTML and ZIP')
    print(build(parser.parse_args().folder))
