"""Copy finished daily NBA reports into the reports-branch checkout.

Usage: python tools/publish_reports.py SOURCE_DAILY_REPORTS_DIR REPORTS_BRANCH_DIR

Writes nba/<date>.md, nba/<date>.summary.txt and nba/latest.json. Previews and the
immutable <version>-<date> originals are skipped. A chat assistant or any reader can
fetch nba/latest.json at a fixed time without GitHub credentials.
"""
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

DAY = re.compile(r'^(\d{4}-\d{2}-\d{2})\.md$')


def publish(source, dest):
    source, out = Path(source), Path(dest) / 'nba'
    out.mkdir(parents=True, exist_ok=True)
    dates = sorted(m.group(1) for p in source.glob('*.md') if (m := DAY.match(p.name))) if source.is_dir() else []
    for day in dates:
        shutil.copyfile(source / f'{day}.md', out / f'{day}.md')
        summary = source / f'{day}.summary.txt'
        if summary.exists():
            shutil.copyfile(summary, out / f'{day}.summary.txt')
    if not dates:
        return None
    latest = dates[-1]
    previous = out / 'latest.json'
    old = json.loads(previous.read_text()) if previous.exists() else {}
    if old.get('date_kst') == latest and (out / f'{latest}.summary.txt').exists() == bool(old.get('summary')):
        return old
    info = {
        'date_kst': latest,
        'report': f'nba/{latest}.md',
        'summary': f'nba/{latest}.summary.txt' if (out / f'{latest}.summary.txt').exists() else None,
        'published_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }
    previous.write_text(json.dumps(info, ensure_ascii=False, indent=2) + '\n')
    return info


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(json.dumps(publish(sys.argv[1], sys.argv[2]), ensure_ascii=False))
