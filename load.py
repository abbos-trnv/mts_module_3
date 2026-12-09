"""Run on the supplied server only after confirming the assigned DB account.

No connections or writes unless --execute is explicitly specified.
"""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid

ROOT = Path(__file__).resolve().parent


def ident(value):
    if not re.fullmatch(r'[a-z][a-z0-9_]*', value) or len(value) > 50:
        raise ValueError('Invalid or too long SQL identifier: ' + value)
    return '"' + value + '"'


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def normalized(value):
    return re.sub(r'[^a-z0-9]', '', value.lower())


def choose(columns, aliases):
    found = [i for i, c in enumerate(columns) if normalized(c) in aliases]
    if len(found) != 1:
        raise ValueError(f'Cannot identify {aliases}; actual columns: {columns}')
    return found[0]


def psql_args(user):
    return ['psql', '-X', '-w', '-v', 'ON_ERROR_STOP=1',
            '-h', os.environ.get('PGHOST', 'team-05-nn'),
            '-p', os.environ.get('PGPORT', '5432'),
            '-U', user, '-d', 'idp']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        parser.exit(message='No server actions performed. Read README and configure config.env before --execute.\n')
    schema = os.environ['TEAM_SCHEMA']
    user = os.environ['DB_USER']
    person = os.environ.get('PERSON', 'auturgunov')
    if not re.fullmatch(r'team\d{2}', schema):
        raise ValueError('TEAM_SCHEMA must be the assigned teamNN schema')
    prefix = schema + '_' + person
    for value in (schema, prefix, user):
        ident(value)
    host = os.environ['GPFDIST_HOST']
    if host == 'SET_ME' or not re.fullmatch(r'[A-Za-z0-9.-]+', host) or host in ('localhost', '127.0.0.1'):
        raise ValueError('Specify a gpfdist hostname reachable from both segments')
    port = int(os.environ.get('GPFDIST_PORT', '8081'))
    if not 1 <= port <= 65535:
        raise ValueError('Invalid gpfdist port')
    command = psql_args(user)
    identity = subprocess.run(command + ['-At', '-c',
        'SELECT current_user, current_database();'], check=True, text=True,
        capture_output=True).stdout.strip()
    if identity != user + '|idp':
        raise RuntimeError('Unexpected DB identity: ' + identity)
    # Inspect shared reference schema without changing it.
    zone_columns = subprocess.run(command + ['-At', '-c',
        "SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
        "AND table_name='taxi_zones' ORDER BY ordinal_position;"],
        check=True, text=True, capture_output=True).stdout.strip().splitlines()
    zone_id = zone_columns[choose(zone_columns, {'locationid', 'location_id', 'zoneid'})]
    zone_name = zone_columns[choose(zone_columns, {'zone', 'zonename'})]
    source = Path(os.environ.get('SOURCE_CSV', '/srv/gpfdist/taxi_small.csv'))
    raw_bytes = source.stat().st_size
    if not 0 < raw_bytes <= 500 * 1024 * 1024:
        raise ValueError('Expected a nonempty CSV no larger than 500 MiB')
    with source.open(newline='', encoding='utf-8-sig') as handle:
        reader = csv.reader(handle, strict=True)
        headers = next(reader)
        count = 0
        for row in reader:
            if len(row) != len(headers):
                raise ValueError(f'CSV record {count + 2}: inconsistent field count')
            count += 1
    if count == 0:
        raise ValueError('No data rows')
    pickup = choose(headers, {'tpeppickupdatetime', 'lpeppickupdatetime', 'pickupdatetime'})
    distance = choose(headers, {'tripdistance'})
    amount = choose(headers, {'totalamount'})
    location = choose(headers, {'pulocationid', 'pickuplocationid'})
    target_dir = Path('/srv/gpfdist') / schema
    if not target_dir.is_dir():
        raise RuntimeError('Assigned gpfdist directory does not exist: ' + str(target_dir))
    filename = prefix + '_' + uuid.uuid4().hex + '.csv'
    staged = target_dir / filename
    output = ROOT / 'output' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output.mkdir(parents=True, exist_ok=False)
    ext = ident(schema) + '.' + ident(prefix + '_ext')
    taxi = ident(schema) + '.' + ident(prefix + '_taxi')
    daily = ident(schema) + '.' + ident(prefix + '_daily')
    metadata = dict(identity=identity, source_rows=count, source_bytes=raw_bytes,
                    csv_header=headers, prefix=prefix, executed=False)
    metadata_path = output / 'input.json'
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    template = (ROOT / 'pipeline.sql').read_text(encoding='utf-8')
    values = dict(EXT=ext, TAXI=taxi, DAILY=daily, ROWS=str(count),
        URL=literal(f'gpfdist://{host}:{port}/{schema}/{filename}'),
        COLUMNS=',\n'.join(f'c{i} TEXT' for i in range(len(headers))),
        PICKUP=f'c{pickup}', DISTANCE=f'c{distance}', AMOUNT=f'c{amount}',
        LOCATION=f'c{location}', ZONE_ID='z.' + '"' + zone_id.replace('"', '""') + '"',
        ZONE_NAME='z.' + '"' + zone_name.replace('"', '""') + '"',
        EXPECTED_USER=literal(user), TAXI_REG=literal(taxi), DAILY_REG=literal(daily))
    for key, value in values.items():
        template = template.replace('{{' + key + '}}', value)
    if '{{' in template:
        raise ValueError('Unresolved SQL placeholders')
    sql_path = output / 'executed.sql'
    sql_path.write_text(template, encoding='utf-8')
    # An exclusive, unique destination prevents replacing any other user's file.
    with source.open('rb') as src, staged.open('xb') as dst:
        shutil.copyfileobj(src, dst)
    staged.chmod(0o644)
    succeeded = False
    try:
        with (output / 'results.log').open('w', encoding='utf-8') as log:
            subprocess.run(command + ['-a', '-f', str(sql_path)], stdout=log,
                           stderr=subprocess.STDOUT, check=True, text=True)
        succeeded = True
    finally:
        # Exact file created by this process; never delete the shared source CSV.
        staged.unlink(missing_ok=True)
        metadata.update(executed=True, sql_success=succeeded, staged_csv_removed=not staged.exists())
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS. Record actual results from:', output)


if __name__ == '__main__':
    main()
