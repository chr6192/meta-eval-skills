#!/usr/bin/env bash
# prep_data.sh — Pull 100 WildBench v2 rows via HF datasets-server REST API.
#
# Zero-install: only curl + python3 stdlib (json / sys). No pip needed.
# Output: wildbench_demo.jsonl (100 lines, one JSON object per line)
#
# Data source: https://huggingface.co/datasets/allenai/WildBench
# Each row includes: session_id, conversation_input, checklist, references,
# primary_tag. We extract: id, input, gold_checklist, reference_gpt4,
# primary_tag.

set -e

OUT="wildbench_demo.jsonl"

if [ -f "$OUT" ]; then
    echo "[prep_data] $OUT already exists ($(wc -l < "$OUT") lines); skipping download."
    echo "            Delete it to re-fetch: rm $OUT"
    exit 0
fi

echo "[prep_data] fetching 100 rows from HF datasets-server..."

curl -sL \
    "https://datasets-server.huggingface.co/rows?dataset=allenai%2FWildBench&config=v2&split=test&offset=0&length=100" \
  | python3 -c "
import json, sys

data = json.load(sys.stdin)
rows = data.get('rows', [])
if not rows:
    print('ERROR: no rows returned from HF datasets-server', file=sys.stderr)
    sys.exit(1)

written = 0
for row in rows:
    r = row['row']
    # conversation_input is a list of turns; take the last user turn as 'input'
    turns = r.get('conversation_input', [])
    last_user = ''
    for t in reversed(turns):
        if t.get('role') == 'user':
            last_user = t.get('content', '')
            break
    if not last_user:
        continue  # skip rows with no user content

    refs = r.get('references', {})
    ref_gpt4 = refs.get('gpt-4', '') or refs.get('gpt4', '')

    print(json.dumps({
        'id': r['session_id'],
        'input': last_user,
        'gold_checklist': r.get('checklist', []),
        'reference_gpt4': ref_gpt4,
        'primary_tag': r.get('primary_tag', ''),
    }, ensure_ascii=False))
    written += 1

print(f'[prep_data] wrote {written} items to wildbench_demo.jsonl', file=sys.stderr)
" > "$OUT"

COUNT=$(wc -l < "$OUT")
echo "[prep_data] wrote $COUNT items to $OUT"
