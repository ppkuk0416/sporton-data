import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location('publish_reports', Path(__file__).parents[1] / 'tools' / 'publish_reports.py')
publish_reports = importlib.util.module_from_spec(spec); spec.loader.exec_module(publish_reports)


def test_publishes_only_finished_days_and_points_latest(tmp_path):
    src = tmp_path / 'daily-reports'; src.mkdir()
    (src / '2026-12-17.md').write_text('old'); (src / '2026-12-18.md').write_text('new')
    (src / '2026-12-18.summary.txt').write_text('summary')
    (src / '2026-12-19-preview.md').write_text('preview')
    (src / 'nba-daily-v2-2026-12-18.md').write_text('original')
    dest = tmp_path / 'branch'
    info = publish_reports.publish(src, dest)
    assert info['date_kst'] == '2026-12-18' and info['summary'] == 'nba/2026-12-18.summary.txt'
    names = sorted(p.name for p in (dest / 'nba').iterdir())
    assert names == ['2026-12-17.md', '2026-12-18.md', '2026-12-18.summary.txt', 'latest.json']
    assert json.loads((dest / 'nba' / 'latest.json').read_text())['report'] == 'nba/2026-12-18.md'


def test_republish_same_day_keeps_latest_unchanged(tmp_path):
    src = tmp_path / 's'; src.mkdir(); (src / '2026-12-18.md').write_text('x'); (src / '2026-12-18.summary.txt').write_text('y')
    first = publish_reports.publish(src, tmp_path / 'b')
    before = (tmp_path / 'b' / 'nba' / 'latest.json').read_text()
    assert publish_reports.publish(src, tmp_path / 'b') == first
    assert (tmp_path / 'b' / 'nba' / 'latest.json').read_text() == before


def test_empty_source_publishes_nothing(tmp_path):
    assert publish_reports.publish(tmp_path / 'missing', tmp_path / 'b') is None
