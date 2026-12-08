import sqlite3
from pathlib import Path

db = Path(r"D:\PersonProjects\DramaClip\data\data.db")
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row

tables = [r[0] for r in conn.execute("select name from sqlite_master where type='table' order by name")]
print("TABLES:", tables)

for table in ("projects", "episodes", "narration_plans", "export_jobs"):
    if table not in tables:
        continue
    print(f"\n{table}:")
    rows = conn.execute(f"select * from {table} order by rowid desc limit 5").fetchall()
    for row in rows:
        d = dict(row)
        for key in list(d):
            if isinstance(d[key], bytes):
                d[key] = f"<bytes {len(d[key])}>"
        print(d)
