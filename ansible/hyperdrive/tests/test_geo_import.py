"""Offline tests for the geo import script. Python stdlib + bash only.

Run: python3 -m unittest discover -s ansible/hyperdrive/tests
"""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

HYPERDRIVE = Path(__file__).resolve().parents[1]
TEMPLATE = HYPERDRIVE / 'templates/crowdsec-geo-import.sh.j2'
PLAYBOOK = HYPERDRIVE / 'playbook.yaml'
SUCCESS = 'node_geo_block_last_success_timestamp_seconds'
STALE = 'node_geo_block_stale_countries'
COUNTRY = 'node_geo_block_country_last_success_timestamp_seconds'

# Representative feeds with the real ipdeny line counts of KP (1) and CU (21).
KP = '175.45.176.0/22\n'
CU = ''.join(f'152.206.{n}.0/24\n' for n in range(21))


def playbook_countries():
    """Parse the blocked_countries mapping out of the playbook without PyYAML."""
    text = PLAYBOOK.read_text()
    block = re.search(r'^ +blocked_countries:\n((?: +[A-Z]{2}: *\d+.*\n)+)', text, re.M)
    assert block, 'blocked_countries mapping not found'
    return {m[1]: int(m[2]) for m in re.finditer(r'([A-Z]{2}): *(\d+)', block[1])}


class PlaybookTest(unittest.TestCase):
    def test_all_seven_countries_have_minimums(self):
        countries = playbook_countries()
        self.assertEqual(set(countries), {'RU', 'IL', 'IR', 'CN', 'KP', 'BY', 'CU'})
        self.assertEqual((countries['KP'], countries['CU']), (1, 21))
        self.assertTrue(all(v >= 1 for v in countries.values()))

    def test_import_is_not_skipped_by_cache(self):
        self.assertNotIn('creates: /opt/geo-block/zones', PLAYBOOK.read_text())


class ImportTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.cache = self.root / 'zones'
        self.metrics = self.root / 'geo_block.prom'
        self.imported = self.root / 'imported'
        self.cache.mkdir()
        self.render({'KP': 1, 'CU': 21})
        self.feed('kp', KP)
        self.feed('cu', CU)
        # Fake curl: copy $TESTDIR/<cc>.zone, fail (22) when there is none.
        self.command('curl', '''while [[ $1 != -o ]]; do shift; done
url=${@: -1}
[[ -f "$TESTDIR/${url##*/}" ]] || exit 22
cp "$TESTDIR/${url##*/}" "$2"
''')
        self.command('sleep', 'exit 0')
        self.command('docker', '''case $* in
  *'decisions import'*) cat > "$TESTDIR/imported"; exit "${IMPORT_RC:-0}" ;;
  *'decisions list'*) echo '[]' ;;
  *) exit 99 ;;
esac
''')

    def render(self, countries):
        # Minimal stand-in for the one Jinja loop in the template, then relocate paths.
        text = TEMPLATE.read_text()
        loop = re.search(r'\{% for .*? endfor %\}', text)
        text = text.replace(loop[0], ' '.join(f'{c}:{m}' for c, m in countries.items()) + ' ')
        self.assertNotIn('{{', text)
        self.assertNotIn('{%', text)
        for source, dest in {'/opt/geo-block/zones': self.cache,
                             '/run/geo-block.lock': self.root / 'lock',
                             '/var/lib/node_exporter/textfile/geo_block.prom': self.metrics}.items():
            text = text.replace(source, str(dest))
        self.script = self.root / 'import.sh'
        self.script.write_text(text)

    def command(self, name, body):
        path = self.root / name
        path.write_text('#!/bin/bash\nset -eu\n' + body)
        path.chmod(0o755)

    def feed(self, cc, content):
        (self.root / f'{cc}.zone').write_text(content)

    def metric_values(self):
        values = {}
        for line in self.metrics.read_text().splitlines():
            if not line.startswith('#'):
                key, value = line.rsplit(' ', 1)
                values[key] = int(value)
        return values

    def run_import(self, rc=0):
        env = {**os.environ, 'PATH': f'{self.root}:{os.environ["PATH"]}',
               'TESTDIR': str(self.root), 'IMPORT_RC': str(rc)}
        return subprocess.run(['bash', str(self.script)], text=True, capture_output=True,
                              timeout=30, env=env)

    def assertFailed(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_kp_and_cu_are_accepted(self):
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.imported.read_text(), KP + CU)
        values = self.metric_values()
        self.assertGreater(values[SUCCESS], 0)
        self.assertEqual(values[STALE], 0)
        self.assertGreater(values[f'{COUNTRY}{{country="KP"}}'], 0)
        self.assertGreater(values[f'{COUNTRY}{{country="CU"}}'], 0)

    def test_below_per_country_minimum_is_rejected(self):
        # 20 CU ranges is below its minimum of 21 although it is "small but plausible".
        self.feed('cu', ''.join(CU.splitlines(True)[:20]))
        result = self.run_import()
        self.assertFailed(result)
        self.assertEqual(self.imported.read_text(), KP)
        self.assertEqual(self.metric_values()[SUCCESS], 0)

    def test_truncated_or_garbage_feed_falls_back_to_cache_without_success(self):
        (self.cache / 'cu.zone').write_text(CU)
        self.metrics.write_text(f'{SUCCESS} 123\n{STALE} 0\n')
        broken = {
            'html': '<html>bad gateway</html>\n',
            'empty': '',
            'missing final newline': CU.rstrip('\n'),
            'cut mid-record': CU + '152.206.2',
            'half the lines': ''.join(CU.splitlines(True)[:10]),
            'bad octet': CU.replace('152.206.0.0', '999.206.0.0'),
            'host bits set': CU.replace('152.206.0.0/24', '152.206.0.1/24'),
            'duplicate range': CU.splitlines()[0] + '\n' + CU,
        }
        for name, content in broken.items():
            with self.subTest(name):
                self.feed('cu', content)
                result = self.run_import()
                self.assertFailed(result)
                self.assertEqual(self.imported.read_text(), KP + CU)  # last-good still imported
                self.assertEqual((self.cache / 'cu.zone').read_text(), CU)
                values = self.metric_values()
                self.assertEqual((values[SUCCESS], values[STALE]), (123, 1))

    def test_download_failure_uses_cache_without_success(self):
        (self.root / 'cu.zone').unlink()
        (self.cache / 'cu.zone').write_text(CU)
        result = self.run_import()
        self.assertFailed(result)
        self.assertEqual(self.imported.read_text(), KP + CU)
        self.assertEqual(self.metric_values()[SUCCESS], 0)

    def test_invalid_cache_is_never_imported(self):
        self.feed('cu', '')
        (self.cache / 'cu.zone').write_text('999.206.0.0/24\n')
        result = self.run_import()
        self.assertFailed(result)
        self.assertEqual(self.imported.read_text(), KP)

    def test_failed_import_keeps_old_timestamps(self):
        self.metrics.write_text(f'{SUCCESS} 123\n{STALE} 0\n{COUNTRY}{{country="KP"}} 100\n')
        result = self.run_import(rc=1)
        self.assertFailed(result)
        values = self.metric_values()
        self.assertEqual(values[SUCCESS], 123)
        self.assertEqual(values[f'{COUNTRY}{{country="KP"}}'], 100)
        self.assertNotIn(f'{COUNTRY}{{country="CU"}}', values)
        # The cache is populated, so the next run retries and then advances.
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        values = self.metric_values()
        self.assertGreater(values[SUCCESS], 123)
        self.assertGreater(values[f'{COUNTRY}{{country="KP"}}'], 100)

    def test_one_stale_country_keeps_overall_timestamp_but_advances_fresh_one(self):
        (self.root / 'cu.zone').unlink()
        (self.cache / 'cu.zone').write_text(CU)
        self.metrics.write_text(f'{SUCCESS} 123\n{STALE} 0\n')
        self.assertFailed(self.run_import())
        values = self.metric_values()
        self.assertEqual(values[SUCCESS], 123)
        self.assertGreater(values[f'{COUNTRY}{{country="KP"}}'], 123)
        self.assertNotIn(f'{COUNTRY}{{country="CU"}}', values)


if __name__ == '__main__':
    unittest.main()
