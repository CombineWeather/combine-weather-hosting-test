"""Mirror public forecast JSON into the hosting test and retain immutable snapshots."""
import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import tempfile
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from urllib.request import Request, urlopen

SOURCE = 'https://combine-weather-scorecard.glisteningcliff5.chatgpt.site'
FILES = ('compare-combine.json', 'compare-dfw.json', 'dfw-outlook.json', 'data.json', 'dfw.json', 'rain-timing.json')
ROOT = Path(__file__).resolve().parent
CT = ZoneInfo('America/Chicago')

def digest(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def validate(payload):
    assert set(payload) == set(FILES), 'Incomplete snapshot'
    a, b = (payload[n] for n in FILES[:2])
    assert a['edition'] in ('am', 'pm') and a['edition'] == b['edition']
    assert a['snapshot_day'] == b['snapshot_day'] and a['cutoff'] == b['cutoff'], 'Publication in progress'
    assert datetime.fromisoformat(a['cutoff']).tzinfo is not None
    assert isinstance(a['sources'], dict) and isinstance(b['sources'], dict)
    assert isinstance(payload['dfw-outlook.json'], list)
    for name in ('data.json', 'dfw.json'):
        assert isinstance(payload[name]['rows'], list)
    return a

def collect():
    payload = {}
    for name in FILES:
        request = Request(SOURCE + '/' + name, headers={'User-Agent': 'CombineWeather-Hosting-Test/1.0', 'Cache-Control': 'no-cache'})
        with urlopen(request, timeout=30) as response:
            assert response.status == 200
            data = response.read(4_000_001)
            assert len(data) <= 4_000_000, 'Unexpected response size'
            payload[name] = json.loads(data)
    validate(payload)
    return payload

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['capture', 'recover'], default='capture')
    parser.add_argument('--scheduled', action='store_true')
    args = parser.parse_args()
    history = ROOT / 'history'
    history.mkdir(exist_ok=True)
    now = datetime.now(CT)
    expected_edition = 'pm' if now.hour >= 17 else 'am'
    if args.mode == 'capture':
        deadline = time.monotonic() + (2700 if args.scheduled else 0)
        while True:
            try:
                payload = collect()
                edition = validate(payload)
                if args.scheduled:
                    assert edition['snapshot_day'] == now.date().isoformat() and edition['edition'] == expected_edition, 'Expected edition not published yet'
                break
            except Exception as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeError('No complete expected publication; existing test site retained') from exc
                time.sleep(60)
        sha = digest(payload)
        snapshot_path = history / (edition['snapshot_day'] + '-' + edition['edition'] + '-' + sha[:16] + '.json')
        record = {'schema': 1, 'captured_utc': datetime.now(timezone.utc).isoformat(), 'source': SOURCE, 'sha256': sha, 'payload': payload}
        if not snapshot_path.exists():
            snapshot_path.write_text(json.dumps(record, indent=2, allow_nan=False) + '\n')
        # The saved snapshot, rather than the live website, is the publishing input.
        (ROOT / 'latest-snapshot.txt').write_text(snapshot_path.name + '\n')
    else:
        name = (ROOT / 'latest-snapshot.txt').read_text().strip()
        assert Path(name).name == name and name.endswith('.json')
        snapshot_path = history / name
    record = json.loads(snapshot_path.read_text())
    payload = record['payload']
    assert digest(payload) == record['sha256'], 'Snapshot checksum mismatch'
    edition = validate(payload)
    # Recreate all public JSON from durable repository history in an empty directory.
    with tempfile.TemporaryDirectory() as clean:
        restored = Path(clean)
        for name, value in payload.items():
            (restored / name).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
        recovered = {name: json.loads((restored / name).read_text()) for name in FILES}
        assert digest(recovered) == record['sha256']
        public = ROOT / 'published'
        public.mkdir(exist_ok=True)
        for name in FILES:
            (public / name).write_bytes((restored / name).read_bytes())
    run_id = os.environ.get('GITHUB_RUN_ID', 'local')
    checked = datetime.now(timezone.utc).isoformat()
    status = {'test_only': True, 'mode': args.mode, 'run_id': run_id, 'checked_utc': checked, 'snapshot': snapshot_path.name, 'sha256': record['sha256'], 'restored_files': len(FILES), 'history_snapshots': len(list(history.glob('*.json'))), 'source_cutoff': edition['cutoff'], 'source_edition': edition['edition'], 'source_snapshot_day': edition['snapshot_day'], 'source_captured_utc': record['captured_utc']}
    (ROOT / 'test-status.json').write_text(json.dumps(status, indent=2) + '\n')
    links = ''.join('<li><a href="published/' + n + '">' + n + '</a></li>' for n in FILES)
    page = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Combine Weather | Automation Test</title><link rel="icon" href="/favicon.svg?v=2"><style>body{font:18px system-ui;max-width:800px;margin:7vh auto;padding:24px;background:#102033;color:white;line-height:1.6}a{color:#7dd3fc}strong{color:#86efac}code{overflow-wrap:anywhere}</style></head><body><h1>Combine Weather</h1><h2>Automatic publishing and recovery test</h2><p><strong>Test site — not the official forecast website.</strong></p>'''
    page += '<p>Source edition: ' + html.escape(edition['snapshot_day'] + ' ' + edition['edition'].upper()) + '. Cutoff: ' + html.escape(edition['cutoff']) + '.</p>'
    page += '<p>Test mode: <strong>' + args.mode + '</strong>. Six public data files restored successfully from a saved archive.</p>'
    page += '<p>Test completed: ' + html.escape(checked) + '. This is a test/copy timestamp, not a forecast issue time.</p>'
    page += '<p>Saved snapshots: ' + str(status['history_snapshots']) + '. GitHub run: ' + html.escape(run_id) + '.</p><ul>' + links + '</ul><p><a href="test-status.json">Verification details</a> · <a href="' + SOURCE + '">Existing weather website</a></p></body></html>\n'
    (ROOT / 'index.html').write_text(page)
    print(json.dumps(status, indent=2))

if __name__ == '__main__':
    main()
