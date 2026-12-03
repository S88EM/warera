import sqlite3
import json

conn = sqlite3.connect('data/clan_history.db')
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table';")
print('Tables:', c.fetchall())

c.execute("PRAGMA table_info(clan_damage_snapshots);")
columns = [col[1] for col in c.fetchall()]
print('Columns:', columns)

c.execute("SELECT * FROM clan_damage_snapshots WHERE user_id='69ade93196ad901df632d374' ORDER BY game_date DESC LIMIT 10;")
rows = c.fetchall()
print(f'Found {len(rows)} snapshots for Needflmar:')
for r in rows:
    row_dict = dict(zip(columns, r))
    print(row_dict)

with open('data/clan_targets.json', 'r', encoding='utf-8') as f:
    targets_data = json.load(f)
print("\nNeedflmar target in clan_targets.json:")
for date_key, day_dict in targets_data.get('dates', {}).items():
    if 'needflmar' in day_dict:
        print(f"Date {date_key}:", json.dumps(day_dict['needflmar'], indent=2))
